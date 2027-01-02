'use strict';
const $ = id => document.getElementById(id);
const PAGE = 50;
const ACTIVE = ['working', 'waiting', 'blocked'];
const LABEL = {working:'Working', waiting:'Waiting', blocked:'Blocked', finished:'Finished', stopped:'Stopped', interrupted:'Interrupted', lost_contact:'Lost contact', exited:'Exited'};
const state = {compose:null, drafts:{}, starting:null, startDraft:{}, startJobs:{}, folds:{}, view:'today', filter:'', sessions:[], events:[], before:null, more:false, selected:null, detailEvents:[], detailMessages:[], detailTranscript:[], detailMedia:[], media:[], detailScroll:'', detailBefore:null, detailMore:false, synced:null, live:false, request:0, detailRequest:0};
let timer;
function workTitle(row) { return row.goal || row.title || row.step || row.outcome || row.topic || agentName(row)+' on '+hostName(row); }
const loadedVersion=document.documentElement.dataset.axonVersion;
const RELOAD_STATE='axon:reload-state';
let restoredDraft=null;
try {
  const saved=JSON.parse(sessionStorage.getItem(RELOAD_STATE)||'null');
  if (saved) {state.drafts=saved.drafts||{};state.compose=saved.compose||null;restoredDraft=saved.detail||null;}
  sessionStorage.removeItem(RELOAD_STATE);
} catch {}
function observeVersion(response) {
  const version=response.headers.get('X-Axon-Version');
  if (!loadedVersion || !version || loadedVersion===version || state.reloading) return;
  // Let an in-flight send settle before capturing its draft or navigating away.
  if (document.querySelector('.message-form button:disabled, .card-composer .send-button:disabled')) return;
  const detail=state.selected ? {...state.selected,text:$('message-text').value} : null;
  const saved={drafts:state.drafts,compose:state.compose,detail};
  try {sessionStorage.setItem(RELOAD_STATE,JSON.stringify(saved));}
  catch {if(detail?.text || Object.values(state.drafts).some(Boolean)) return;}
  state.reloading=true;route();location.reload();
}
async function checkVersion() {
  if (document.hidden || state.versionChecking) return;
  state.versionChecking=true;state.versionChecked=Date.now();
  try {observeVersion(await fetch('/health',{cache:'no-store',signal:AbortSignal.timeout(8000)}));}
  catch {} // Normal activity refresh handles outage messages and retry.
  finally {state.versionChecking=false;}
}


function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined && text !== null) element.textContent = String(text);
  return element;
}
function quotaCountdown(seconds) {
  const minutes=Math.max(0,Math.ceil(seconds/60)), hours=Math.floor(minutes/60), days=Math.floor(hours/24);
  return days ? days+'d '+hours%24+'h' : hours ? hours+'h '+minutes%60+'m' : minutes+'m';
}
function renderResources(values=[]) {
  const inference=values.filter(row=>row.provider==='inference');
  const rows=values.filter(row=>row.provider!=='inference');
  for(const provider of ['codex','claude']) if(!rows.some(row=>row.provider===provider)) rows.push({provider,account:'primary',windows:[]});
  rows.sort((a,b)=>['codex','claude'].indexOf(a.provider)-['codex','claude'].indexOf(b.provider) || a.account.localeCompare(b.account));
  const now=Date.now()/1000;
  const view=rows.map(row=>{
    // An empty window blocks the account until its reset; when both are empty, the later reset is the one that matters.
    const blocking=row.windows.filter(item=>item.used_percent!=null && item.used_percent>=100 && !(item.resets_at!=null && item.resets_at<=now));
    const until=blocking.length ? Math.max(...blocking.map(item=>item.resets_at ?? Infinity)) : null;
    return {provider:row.provider,account:row.account,
    stale:!!row.observed_at && now-row.observed_at>300,
    updated:row.observed_at ? relative(row.observed_at) : null,
    unavailable:until===null ? null : Number.isFinite(until) ? quotaCountdown(until-now) : 'Reset unknown',
    windows:['short','weekly'].map(name=>{
      const window=row.windows.find(item=>item.name===name), expired=window?.resets_at!=null && window.resets_at<=now;
      const remaining=window?.used_percent!=null && !expired ? Math.max(0,Math.min(100,100-window.used_percent)) : null;
      const minutes=window?.window_minutes || (name==='short'?300:10080);
      return {name,label:name==='weekly'?'Weekly':minutes<60?minutes+'m':minutes/60+'h',remaining,
        reset:expired?'Awaiting update':window?.resets_at ? 'Resets in '+quotaCountdown(window.resets_at-now) : 'Reset unknown'};
    })};});
  const signature=JSON.stringify([view,inference.map(row=>({...row,stale:now-row.observed_at>30})),state.historyStamp]);if(state.resourceSignature===signature)return;state.resourceSignature=signature;
  const fragment=document.createDocumentFragment();
  const counted=new Set();
  for(const row of view){
    const panel=node('article','resource-panel agent-'+row.provider+(row.stale?' stale':'')+(row.unavailable?' unavailable':''));
    const header=node('div','resource-heading');
    const panelName=node('h2','',agentName({agent:row.provider})+(row.account==='primary'?'':' · '+row.account));
    panelName.prepend(agentMark({agent:row.provider}));
    header.append(panelName,node('span','resource-age',!row.updated?'Waiting for data':(row.stale?'Stale · ':'Updated ')+row.updated));
    panel.append(header);
    const windows=node('div','resource-windows');
    for(const window of row.windows){
      const box=node('div','resource-window'), label=node('div','quota-label');
      label.append(node('span','',window.label),node('strong','',window.remaining===null?'Unknown':Math.floor(window.remaining)+'% left'));
      const bar=node('div','quota-bar'+(window.remaining===null?' unknown':window.remaining<=10?' low':window.remaining<=25?' limited':''));
      bar.setAttribute('role','progressbar');bar.setAttribute('aria-label',agentName({agent:row.provider})+' '+window.label+' remaining');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax','100');
      if(window.remaining!==null){bar.setAttribute('aria-valuenow',String(window.remaining));const fill=node('span','quota-fill');fill.style.width=window.remaining+'%';bar.append(fill);}else bar.setAttribute('aria-valuetext','Unknown');
      box.append(label,bar,node('div','quota-reset',window.reset));windows.append(box);
    }
    panel.append(windows);
    // Tokens belong to the agent, not an account, so they sit on that agent's first panel.
    if(!counted.has(row.provider)){counted.add(row.provider);const line=tokenLine(state.tokens?.[row.provider]);if(line)panel.append(line);}
    if(row.unavailable){
      const overlay=node('div','unavailable-overlay');
      overlay.append(node('span','unavailable-label','Out of tokens'),node('strong','unavailable-countdown',row.unavailable),node('span','unavailable-label','until reset'));
      windows.setAttribute('aria-hidden','true');panel.append(overlay);
    }
    fragment.append(panel);
  }
  for(const row of inference){
    const stale=now-row.observed_at>30;
    const panel=node('article','resource-panel inference-panel'+(stale?' stale':''));
    const header=node('div','resource-heading');
    header.append(node('h2','',row.account+' · Inference'),node('span','resource-age',stale?'Stale · '+inferenceAge(row.observed_at):row.online?'Live':'Endpoint offline'));
    panel.append(header);
    // Left: what the hardware is doing now and the headline numbers. Right: load over the horizon.
    const body=node('div','inference-body'), current=node('div','inference-now');
    const gpus=row.gpus||[];
    if(gpus.length){
      // A host collector reports real device utilization; the bar says whether the GPU is idle or working.
      for(const gpu of gpus){
        const detail=[gpu.power_watts==null?null:fmt(gpu.power_watts,' W'),gpu.temperature_c==null?null:fmt(gpu.temperature_c,' °C')].filter(Boolean);
        current.append(activityBar(row,gpu.utilization_percent,gpu.name||'GPU','busy',detail.join(' · ')||'Power not reported'));
      }
    }else{
      // Polling reaches only the endpoint, which never reports hardware; KV cache is the one occupancy share it does give.
      current.append(activityBar(row,row.online?row.metrics.kv_cache_percent:null,'KV cache','used',row.online?'No host GPU telemetry':'Endpoint offline'));
    }
    const stats=node('div','inference-stats');
    const show=(value,label)=>{const stat=node('div','inference-stat');stat.append(node('strong','',value),node('span','',label));stats.append(stat);};
    if(row.online){
      show(row.metrics.generation_tps==null?'–':Math.round(row.metrics.generation_tps)+'','tok/s');
      show((row.metrics.running??'–')+'/'+(row.metrics.queued??'–'),'run/queue');
    }
    // An APU keeps its weights in shared memory, so that is the pool worth watching when it exists.
    const gib=bytes=>Math.round(bytes/1073741824);
    for(const gpu of gpus){
      const [used,total]=gpu.shared_total_bytes!=null?[gpu.shared_used_bytes,gpu.shared_total_bytes]:[gpu.memory_used_bytes,gpu.memory_total_bytes];
      if(used!=null&&total!=null)show(gib(used)+'/'+gib(total),'GiB');
    }
    current.append(stats);body.append(current);
    const history=state.history?.[row.account];
    if(history) body.append(trendChart(history,'output_tps','Output',' tok/s'));
    panel.append(body);
    const line=tokenLine(history?.tokens);if(line)panel.append(line);
    fragment.append(panel);
  }
  // One row to watch everything, one disclosure to open the detail grid beneath it.
  const container=$('resources');
  const strip=node('div','resource-strip');
  for(const item of view){
    const seg=node('span','strip-seg agent-'+item.provider+(item.stale?' stale':''));
    seg.append(node('b','strip-name',agentName({agent:item.provider})+(item.account==='primary'?'':' · '+item.account)));
    for(const window of item.windows){
      seg.append(miniBar(agentName({agent:item.provider}),window));
      seg.append(node('b','strip-pct',window.remaining===null?'?':Math.floor(window.remaining)+'%'));
    }
    if(item.unavailable)seg.append(node('b','out-label','out · '+item.unavailable));
    strip.append(seg);
  }
  for(const item of inference){
    const stale=now-item.observed_at>30;
    const seg=node('span','strip-seg inference-seg'+(stale?' stale':''));
    const spark=miniSpark(state.history?.[item.account]);
    seg.setAttribute('title',inferenceSummary(item,stale));
    seg.append(node('b','strip-name',item.account),spark.node);
    if(!item.online)seg.append(node('span','strip-detail','offline'));
    else if(stale)seg.append(node('span','strip-detail','stale '+inferenceAge(item.observed_at)));
    else{
      const series=spark.name ? state.history?.[item.account]?.series?.[spark.name] : null;
      const value=spark.name==='output_tps' ? item.metrics?.generation_tps : series?.length ? series[series.length-1][1] : null;
      seg.append(node('b','strip-pct',value==null?'–':Math.round(value)+(spark.name==='output_tps'?' tok/s':'%')));
    }
    strip.append(seg);
  }
  const compact=resourcesCompact();
  const toggle=node('button','strip-toggle');toggle.type='button';
  const chevron=node('span','collapse-chevron',compact?'▸':'▾');
  toggle.append(chevron);
  const labelState=expanded=>toggle.setAttribute('aria-label',expanded?'Collapse resource details':'Expand resource details');
  toggle.setAttribute('aria-expanded',String(!compact));labelState(!compact);
  toggle.addEventListener('click',()=>{
    const next=!container.classList.contains('compact');
    container.classList.toggle('compact',next);chevron.textContent=next?'▸':'▾';
    toggle.setAttribute('aria-expanded',String(!next));labelState(!next);
    try{localStorage.setItem(COMPACT_KEY,next?'1':'0');}catch{}
  });
  strip.append(toggle);
  const panels=document.createElement('div');panels.className='resource-panels';
  // Phones give inference panels their own full rows, so only the quota panels share the first.
  panels.style.setProperty('--resource-count',String(Math.max(1,fragment.children.length)));
  panels.style.setProperty('--quota-count',String(Math.max(1,view.length)));
  panels.append(fragment);
  container.classList.toggle('compact',compact);
  container.replaceChildren(strip,panels);
}
function statusName(value) { return Object.hasOwn(LABEL, value) ? value : 'lost_contact'; }
function status(value) {
  const key = statusName(value), span = node('span', 'status-label '+key);
  span.append(node('i', 'status-dot '+key), document.createTextNode(LABEL[key]));
  return span;
}
function relative(at) {
  const seconds = Math.max(0, Math.floor(Date.now()/1000-Number(at)));
  if (seconds < 60) return 'just now';
  if (seconds < 3600) return Math.floor(seconds/60)+'m ago';
  if (seconds < 86400) return Math.floor(seconds/3600)+'h ago';
  return Math.floor(seconds/86400)+'d ago';
}
function fmt(value, suffix='') { return value==null ? 'Unknown' : Number(value).toFixed(1)+suffix; }
function activityBar(row, used, label, verb, note) {
  // Activity, not headroom: the bar fills as the device works, so idle reads as empty at a glance.
  const busy = used==null ? null : Math.max(0, Math.min(100, used));
  const box = node('div','resource-window'), caption = node('div','quota-label');
  caption.append(node('span','',label), node('strong','',busy===null?'Unknown':Math.round(busy)+'% '+verb));
  const bar = node('div','quota-bar activity-bar'+(busy===null?' unknown':busy<5?' idle':''));
  bar.setAttribute('role','progressbar'); bar.setAttribute('aria-label',row.account+' '+label+' '+verb);
  bar.setAttribute('aria-valuemin','0'); bar.setAttribute('aria-valuemax','100');
  if (busy!==null) { bar.setAttribute('aria-valuenow',String(busy)); const fill = node('span','quota-fill'); fill.style.width = busy+'%'; bar.append(fill); }
  else bar.setAttribute('aria-valuetext','Unknown');
  box.append(caption, bar, node('div','quota-reset',note));
  return box;
}
function trendChart(history, name, label, unit) {
  const chart=node('figure','trend');
  const points=(history.series[name]||[]).filter(point=>point[1]!=null);
  const span='last '+horizonName(history.range);
  if(!points.length){chart.append(node('figcaption','trend-label',label),node('div','trend-empty','No samples'),node('div','trend-note',span));return chart;}
  const end=Math.max(...Object.values(history.series).flatMap(series=>series.map(point=>point[0]))), start=end-history.range;
  const peak=Math.max(...points.map(point=>point[1])), top=peak>0 ? peak*1.1 : 1;
  const value=v=>(v>=100||Number.isInteger(v) ? Math.round(v) : v.toFixed(1))+unit;
  // A long span's last step is an average, and the live reading sits beside the chart, so the chart leads with its peak.
  const resting='peak '+value(peak);
  const caption=node('figcaption','trend-label'), reading=node('strong','',resting);
  caption.append(node('span','',label),reading);
  const W=240, H=48, x=at=>(at-start)/(end-start||1)*W, y=v=>H-1-Math.min(v,top)/top*(H-2);
  // Break the line where Prometheus has no sample instead of drawing across the gap.
  const runs=[];let run=[];
  for (const [i,point] of points.entries()) {
    if (i && point[0]-points[i-1][0]>history.step*1.5) {runs.push(run);run=[];}
    run.push(point);
  }
  runs.push(run);
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);svg.setAttribute('preserveAspectRatio','none');
  svg.setAttribute('role','img');svg.setAttribute('aria-label',`${label}, ${span}: ${resting}`);
  const draw=(tag,cls,attrs)=>{const el=document.createElementNS('http://www.w3.org/2000/svg',tag);el.setAttribute('class',cls);for(const k in attrs)el.setAttribute(k,attrs[k]);svg.append(el);return el;};
  draw('line','trend-base',{x1:0,x2:W,y1:H-.5,y2:H-.5});
  for (const part of runs) {
    const line=part.map(point=>x(point[0]).toFixed(1)+','+y(point[1]).toFixed(1)).join(' ');
    draw('polygon','trend-area',{points:`${x(part[0][0]).toFixed(1)},${H} ${line} ${x(part[part.length-1][0]).toFixed(1)},${H}`});
    draw('polyline','trend-line',{points:part.length>1 ? line : line+' '+(x(part[0][0])+1).toFixed(1)+','+y(part[0][1]).toFixed(1)});
  }
  const cursor=draw('line','trend-cursor',{x1:0,x2:0,y1:0,y2:H});
  const note=node('div','trend-note',span);
  svg.addEventListener('pointermove',event=>{
    const box=svg.getBoundingClientRect(), at=start+(event.clientX-box.left)/box.width*(end-start);
    const point=points.reduce((best,p)=>Math.abs(p[0]-at)<Math.abs(best[0]-at)?p:best);
    cursor.setAttribute('x1',x(point[0]));cursor.setAttribute('x2',x(point[0]));chart.classList.add('hover');
    reading.textContent=value(point[1]);note.textContent=history.range>86400 ? new Date(point[0]*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}) : clock(point[0]);
  });
  svg.addEventListener('pointerleave',()=>{chart.classList.remove('hover');reading.textContent=resting;note.textContent=span;});
  chart.append(caption,svg,note);
  return chart;
}
function tokenCount(n) { return n>=1e9 ? (n/1e9).toFixed(1)+'B' : n>=1e6 ? (n/1e6).toFixed(1)+'M' : n>=1e3 ? Math.round(n/1e3)+'k' : String(Math.round(n)); }
function tokenLine(tokens) {
  // Sent up includes cached context, which dominates agent sessions, so its share is said rather than hidden.
  if (!tokens || tokens.input==null && tokens.output==null) return null;
  const line=node('div','token-line'), span=$('period').value==='all' ? 'any time' : horizonName(Number($('period').value));
  line.append(node('span','token-label','Tokens · '+span),node('strong','','↑ '+tokenCount(tokens.input||0)+'  ↓ '+tokenCount(tokens.output||0)));
  if (tokens.cached) line.title=Math.round(tokens.cached/Math.max(1,tokens.input)*100)+'% of tokens sent were cached'+(tokens.sessions ? ' · '+tokens.sessions+' sessions' : '');
  return line;
}
// One session's running totals, as its agent counts them.
function sessionTokens(tokens) {
  if (!tokens || !(tokens.input || tokens.output)) return null;
  const cached=tokens.cached ? ', '+Math.round(tokens.cached/Math.max(1,tokens.input)*100)+'% of it cached' : '';
  return {short:'↑'+tokenCount(tokens.input||0)+' ↓'+tokenCount(tokens.output||0),
          long:tokenCount(tokens.input||0)+' sent'+cached+' · '+tokenCount(tokens.output||0)+' received'};
}
function horizonName(seconds) { return seconds>=86400 ? seconds/86400+'d' : seconds>=3600 ? seconds/3600+'h' : seconds/60+'m'; }
// Trends come from the server's Prometheus; a server without one answers 404 and the panel keeps its live readings only.
// Agent token totals ride the same once-a-minute refresh.
async function loadHistory() {
  const accounts=state.historyOff ? [] : (state.resources||[]).filter(row=>row.provider==='inference').map(row=>row.account);
  state.historyAt=Date.now();
  const range=$('period').value==='all' ? 2592000 : Number($('period').value), history={};
  for (const account of accounts) {
    try { history[account]=await api('/resources/history',new URLSearchParams({account,range})); }
    catch (error) { if (/ 404\./.test(error.message)) state.historyOff=true; }
  }
  try { state.tokens=(await api('/resources/tokens',new URLSearchParams({since:$('period').value==='all' ? 0 : Math.floor(Date.now()/1000)-range}))).tokens; }
  catch { state.tokens=null; }
  state.history=history;state.historyStamp=state.historyAt;renderResources(state.resources);
}
function inferenceAge(at) {
  // Inference turns stale in 30s, too soon for relative()'s minute floor to read as stale.
  const seconds = Math.max(0, Math.floor(Date.now()/1000-Number(at)));
  return seconds < 60 ? seconds+'s ago' : relative(at);
}
const COMPACT_KEY='axon:resources-compact';
function resourcesCompact() {
  // The strip is the resting state on every screen; width decides how much of each segment fits.
  try { const saved=localStorage.getItem(COMPACT_KEY); if(saved!==null) return saved==='1'; } catch {}
  return true;
}
function miniBar(label,window) {
  // Tiny bar for the strip: fill is amount left, identity rides on the agent color.
  const bar=node('span','mini-bar'+(window.remaining===null?' unknown':''));
  if(window.remaining!==null){const fill=node('i');fill.style.width=window.remaining+'%';bar.append(fill);}
  const detail=label+' '+window.label+': '+(window.remaining===null?'unknown':Math.floor(window.remaining)+'% left');
  bar.setAttribute('title',detail);bar.setAttribute('role','progressbar');bar.setAttribute('aria-label',detail);
  bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax','100');
  if(window.remaining!==null)bar.setAttribute('aria-valuenow',String(window.remaining));else bar.setAttribute('aria-valuetext','Unknown');
  return bar;
}
function miniSpark(history) {
  // The strip's inference mark: same glance language as the quota bars, but over time.
  const name=['gpu_busy_percent','output_tps','kv_cache_percent'].find(key=>(history?.series?.[key]||[]).some(point=>point[1]!=null));
  if(!name){const bar=node('span','mini-bar unknown');bar.setAttribute('aria-label','Inference history unavailable');return {node:bar,name};}
  const take=(history.series[name].filter(point=>point[1]!=null)).slice(-48);
  const W=56,H=12,max=Math.max(...take.map(point=>point[1]),1e-9);
  const x=index=>index*(W/Math.max(1,take.length-1)), y=value=>H-1-(value/max)*(H-2);
  const line=take.map((point,index)=>(index?'L':'M')+x(index).toFixed(1)+' '+y(point[1]).toFixed(1)).join('');
  const element=document.createElementNS('http://www.w3.org/2000/svg','svg');
  element.setAttribute('viewBox',`0 0 ${W} ${H}`);element.setAttribute('class','mini-spark');element.setAttribute('aria-hidden','true');
  const area=document.createElementNS('http://www.w3.org/2000/svg','path');
  area.setAttribute('class','mini-spark-area');area.setAttribute('d',line+`L ${W} ${H} L 0 ${H} Z`);
  const stroke=document.createElementNS('http://www.w3.org/2000/svg','path');
  stroke.setAttribute('class','mini-spark-line');stroke.setAttribute('d',line);
  element.append(area,stroke);
  return {node:element,name};
}
function inferenceSummary(row,stale) {
  // The collapsed one-liner: status plus the few numbers worth a glance on a phone.
  const parts=[stale?'stale '+inferenceAge(row.observed_at):row.online?'live':'offline'];
  const metrics=row.metrics||{};
  if(row.online){
    if(metrics.generation_tps!=null)parts.push(Math.round(metrics.generation_tps)+' tok/s');
    parts.push((metrics.running??'–')+'/'+(metrics.queued??'–')+' rq');
  }
  const gpus=row.gpus||[];
  const gib=bytes=>Math.round(bytes/1073741824);
  gpus.forEach((gpu,index)=>{
    if(gpu.utilization_percent!=null)parts.push((gpus.length>1?'GPU'+(index+1)+' ':'gpu ')+Math.round(gpu.utilization_percent)+'%');
    const [used,total]=gpu.shared_total_bytes!=null?[gpu.shared_used_bytes,gpu.shared_total_bytes]:[gpu.memory_used_bytes,gpu.memory_total_bytes];
    if(used!=null&&total!=null)parts.push(gib(used)+'/'+gib(total)+'G');
  });
  if(!gpus.length&&row.online&&metrics.kv_cache_percent!=null)parts.push('kv '+Math.round(metrics.kv_cache_percent)+'%');
  return parts.join(' · ');
}
function clock(at) { return new Date(Number(at)*1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}); }
function date(at) { return new Date(Number(at)*1000).toLocaleDateString([], {month:'long', day:'numeric', year:'numeric'}); }
function key(row) { return row.source+'/'+row.session; }
function agentClass(row) { return ['codex','claude','hermes','pi','opencode'].includes(row.agent) ? 'agent-'+row.agent : 'agent-other'; }
function agentName(row) { return ({codex:'Codex',claude:'Claude',hermes:'Hermes',pi:'Pi',opencode:'OpenCode'})[row.agent] || row.agent || 'Agent'; }
// Marks beside names, vendored in web/icons (see the notice there). Hermes keeps the caduceus it
// prints beside its own name: its icon is a portrait, and portraits blur at the size of a name.
const AGENT_MARKS = {claude:'claude',codex:'openai',pi:'pi',opencode:'opencode'};
const AGENT_GLYPHS = {hermes:'\u2624'};
// Decorative, so the name beside it stays the thing read out; an agent we do not know keeps the plain dot.
function agentMark(row) {
  const mark = AGENT_MARKS[row.agent], glyph = AGENT_GLYPHS[row.agent];
  if (!mark && !glyph) return node('span','agent-dot');
  const icon = mark ? node('span','agent-mark mark-'+mark) : node('span','agent-mark agent-glyph',glyph);
  icon.setAttribute('aria-hidden','true');
  return icon;
}
function hostName(row) { return row.machine || 'Host not reported'; }
const HOST_KINDS = ['laptop', 'desktop', 'server'];
const INPUT_AGENTS = ['claude','codex','hermes','pi','opencode'];
const TOKEN_KEY = 'axon-input-token';
// Input tokens are URL-safe ([A-Za-z0-9_-]); anything else — spaces, newlines, curly quotes and
// zero-width characters smuggled in by mobile keyboards or paste apps — is dropped at both ends,
// so a mangled paste can never poison the Authorization header with a character fetch rejects.
function storedToken() { try { return (localStorage.getItem(TOKEN_KEY) || '').replace(/[^A-Za-z0-9_-]/g,''); } catch { return ''; } }
function storeToken(value) { const clean=(value||'').replace(/[^A-Za-z0-9_-]/g,''); try { clean ? localStorage.setItem(TOKEN_KEY,clean) : localStorage.removeItem(TOKEN_KEY); } catch {} }
function listeningLeft(row) {
  if (!row.wake) return 0;
  const left=Number(row.listening_until||0)-Date.now()/1000;
  return row.effective_state==='waiting' && left>0 ? left : 0;
}
function duration(seconds) { const h=Math.floor(seconds/3600), m=Math.floor(seconds%3600/60); return h ? h+'h '+m+'m' : Math.max(1,m)+'m'; }
function hostIcon(kind) {
  if (!HOST_KINDS.includes(kind)) return null;
  const icon=node('i','host-icon kind-'+kind);
  icon.title=kind[0].toUpperCase()+kind.slice(1);icon.setAttribute('aria-hidden','true');
  return icon;
}
// Older reporters omit the kind; any session from the same host can supply it.
function hostKind(sessions) { return [...sessions].sort((a,b)=>Number(b.updated_at)-Number(a.updated_at)).find(row=>row.machine_kind)?.machine_kind; }
// Minute buckets avoid trading places over near-simultaneous progress reports.
function activityBucket(row) { return Math.floor(Number(row.activity_at ?? row.updated_at)/60); }
function sessionOrder(a,b) {
  return Number(ACTIVE.includes(b.effective_state))-Number(ACTIVE.includes(a.effective_state))
    || activityBucket(b)-activityBucket(a) || key(a).localeCompare(key(b));
}
function boardOrder(a,b) {
  return hostName(a).localeCompare(hostName(b)) || sessionOrder(a,b);
}
function agentOrder([nameA,rowsA],[nameB,rowsB]) {
  const live=rows=>rows.some(row=>ACTIVE.includes(row.effective_state));
  const latest=rows=>Math.max(...rows.map(activityBucket));
  return Number(live(rowsB))-Number(live(rowsA)) || latest(rowsB)-latest(rowsA) || nameA.localeCompare(nameB);
}

const compactFilters=matchMedia('(max-width: 700px)');
function sizeFilterLabels() {
  for (const [id,label] of [['host','Host'],['agent','Agent'],['project','Project']]) {
    $(id).options[0].textContent=compactFilters.matches ? label : 'All '+label.toLowerCase()+'s';
  }
}
compactFilters.addEventListener('change',sizeFilterLabels);
function options(id, values, label) {
  const select=$(id), current=select.value || '';
  const unique=[...new Set(values.filter(Boolean))];
  if (id!=='project') unique.sort();
  if (current && !unique.includes(current)) unique.push(current);
  const signature=JSON.stringify([...unique].sort());
  if (select.dataset.signature===signature) return;
  select.dataset.signature=signature;
  select.replaceChildren(new Option(label,''),...unique.map(value=>new Option(id==='agent'?agentName({agent:value}):value,value)));
  select.value=current;
}
function projectOptions() {
  const select=$('project'), current=select.value;
  const projects=new Map();
  for(const row of state.sessions) if(row.project) projects.set(row.project_key || row.project_id || 'legacy:'+row.project,row.project);
  for(const row of state.projects||[]) projects.set(row.id,row.name);
  const signature=JSON.stringify([...projects].sort());
  if(select.dataset.signature===signature)return;
  select.dataset.signature=signature;
  const names=[...projects.values()];
  select.replaceChildren(new Option('All projects',''),...[...projects].map(([id,name])=>new Option(name+(names.filter(n=>n===name).length>1?' · '+id.slice(0,8):''),id)));
  if(current && !projects.has(current)) select.append(new Option(current,current));
  select.value=current;
}
function query(extra={}) {
  const params = new URLSearchParams(extra);
  for (const name of ['project','agent']) if ($(name).value) params.set(name, $(name).value);
  if ($('host').value) params.set('machine',$('host').value);
  if ($('search').value.trim()) params.set('q', $('search').value.trim());
  if ($('period').value!=='all') params.set('since', String(Math.floor(Date.now()/1000-Number($('period').value))));
  return params;
}
function route() {
  const params = new URLSearchParams({view:state.view});
  for (const id of ['host','project','agent','period','search']) if ($(id).value) params.set(id, $(id).value);
  if (state.filter) params.set('state', state.filter);
  if (state.view==='today' && state.todayFocus) params.set('focus',state.todayFocus);
  if ($('heartbeats').checked) params.set('heartbeats','1');
  if ($('raw-events').checked) params.set('details','1');
  if (state.selected) { params.set('source',state.selected.source); params.set('session',state.selected.session); }
  history.replaceState(null,'','#'+params.toString());
}
async function api(path, params) {
  const response = await fetch(path+(params ? '?'+params : ''), {cache:'no-store',signal:AbortSignal.timeout(8000)});
  observeVersion(response);
  if (!response.ok) throw new Error('The journal returned '+response.status+'.');
  return response.json();
}
function empty(title, detail) {
  const box = node('div','empty'); box.append(node('span','empty-symbol','◌'),node('h2','',title),node('p','',detail)); return box;
}
// What a session last said about itself, in the words that fit its state.
function saying(row) {
  const label=statusName(row.effective_state);
  return label==='blocked' ? row.blocker || row.step : label==='finished' ? row.outcome || row.step
    : row.approval_pending && row.blocked_on==='automation' ? row.step || 'Auto-approving'
    : label==='waiting' && row.blocked_on==='human' && row.activity==='needs approval' ? 'Needs your approval'
    : row.step || row.activity;
}
// A session watched from outside has no inbox. Its host can resume it with a reply, but only while nobody has it open.
function openThere(row) {
  return row.agent==='hermes' ? !['finished','stopped','interrupted','exited'].includes(row.effective_state)
    : row.agent==='claude' && row.liveness==='alive' && ACTIVE.concat('lost_contact').includes(row.effective_state);
}
function takesInput(row) { return INPUT_AGENTS.includes(row.agent) && (!row.watched || hostResumes(row) && !openThere(row)); }
function digestFor(list, match) { return (state.digests?.[list]||[]).find(match); }
// A resumed session can have new work or a different question while its summary catches up.
function sessionDigest(row) { return digestFor('sessions',d=>d.source===row.source&&d.session===row.session&&!d.stale&&d.sentences?.length); }
function fold(id, label, className='', open=false) {
  const box=node('details','fold '+className);box.dataset.fold=id;box.open=id in state.folds?state.folds[id]:open;
  box.addEventListener('toggle',()=>{state.folds[id]=box.open;});
  box.append(node('summary','',label));return box;
}
// Pictures and files hosts ferried from their sessions (AXON_MEDIA), always served from this origin.
function mediaLabel(item) { return item.caption || item.name || (item.kind==='screenshot' ? 'Screenshot' : 'Shared file'); }
function mediaThumb(item, className) {
  if (item.mime.startsWith('image/')) { const img=node('img',className);img.src=item.url;img.alt=mediaLabel(item);img.loading='lazy';img.decoding='async';return img; }
  if (item.mime.startsWith('video/')) { const video=node('video',className);video.src=item.url;video.muted=true;video.preload='metadata';video.setAttribute('aria-label',mediaLabel(item));return video; }
  const file=node('span',className+' media-file');file.append(node('strong','',item.mime==='application/pdf' ? 'PDF' : 'File'),node('span','',item.name || mediaLabel(item)));return file;
}
function mediaLink(item, className) {
  const link=node('a',className);link.href=item.url;link.target='_blank';link.rel='noopener';link.title=mediaLabel(item);
  link.append(mediaThumb(item,'media-thumb'));return link;
}
// A card's row of square thumbnails, newest first; the last says how many more there are.
function cardMedia(media) {
  const shown=(media.recent || [media.latest]).slice(0,6), strip=node('div','card-media');
  shown.forEach((item,i)=>{
    const tile=node('span','card-tile');tile.title=mediaLabel(item);tile.append(mediaThumb(item,'card-thumb'));
    const more=media.count-shown.length;
    if (i===shown.length-1 && more>0) { tile.classList.add('more');tile.append(node('span','media-count','+'+(more+1))); }
    strip.append(tile);
  });
  return strip;
}
function sessionOf(item) { return state.sessions.find(row=>row.source===item.source && row.session===item.session); }
function mediaTile(item, row) {
  const tile=node('figure','media-tile '+agentClass(row||{}));tile.append(mediaLink(item,'media-open'));
  const caption=node('figcaption','media-caption'), open=node('button','media-session',row ? workTitle(row) : 'Session #'+item.session.slice(0,8));open.type='button';
  open.addEventListener('click',()=>openSession(row || item));
  const meta=node('span','media-meta');
  if (row) meta.append(node('span','agent-label',agentName(row)),document.createTextNode(' on '+hostName(row)+' · '));
  meta.append(node('span','',item.kind==='screenshot' ? 'seen' : 'shared'),document.createTextNode(' · '),ago(item.at,'media-time'));
  if (item.caption || item.name) caption.append(node('span','media-label',mediaLabel(item)));
  caption.append(open,meta);tile.append(caption);return tile;
}
// The media of the sessions the filters show, newest first.
function filteredMedia(seconds) {
  const shown=new Map(filteredSessions(seconds).map(row=>[key(row),row]));
  return state.media.filter(item=>shown.has(key(item)) && (!seconds || item.at>=Date.now()/1000-seconds)).map(item=>[item,shown.get(key(item))]);
}
function mediaView(container) {
  const items=filteredMedia($('period').value==='all' ? null : Number($('period').value));
  $('result-count').textContent=count(items.length,'item');
  if (!items.length) { container.append(empty('Nothing shown yet','Set AXON_MEDIA on a host to ferry what its agents share and see. Widen the time horizon to look further back.')); return; }
  let day='', grid;
  for (const [item,row] of items) {
    if (date(item.at)!==day) {day=date(item.at);container.append(node('div','day-heading',day));grid=node('div','media-grid');container.append(grid);}
    grid.append(mediaTile(item,row));
  }
}
// What a session changed in its git checkout. Additions and deletions stay apart: lines are not progress.
function changesShown(changes) {
  return !!changes && (changes.added || changes.removed || changes.files || changes.commits || changes.uncommitted);
}
function changesText(changes, full=false, showLanguages=true) {
  const out=node('span','churn'), parts=[count(changes.files||0,'file')];
  out.append(node('span','churn-added','+'+tokenCount(changes.added||0)),' ',node('span','churn-removed','−'+tokenCount(changes.removed||0)));
  if (changes.commits) parts.push(count(changes.commits,'commit'));
  if (changes.uncommitted) parts.push(changes.uncommitted+' uncommitted');
  const languages=Object.entries(changes.languages||{});
  if (showLanguages && languages.length) parts.push(full ? languages.map(([name,n])=>name+' '+tokenCount(n)).join(', ') : languages.slice(0,2).map(([name])=>name).join(', '));
  out.append(' · '+parts.join(' · '));
  return out;
}
function changesLine(changes, showLanguages=true) {
  if (!changesShown(changes)) return null;
  const line=node('p','card-changes'+(changes.shared?' shared':''));line.append(changesText(changes,false,showLanguages));
  line.title=(changes.shared ? 'Changes in a folder another session also works in, so they include its work. ' : 'Changed in its git checkout since Axon first saw this session. ')
    +'Lockfiles, vendored and generated files are left out.';
  return line;
}
function card(row, grouped=false) {
  const button = node('button','session-card '+agentClass(row)); button.type='button'; button.dataset.sessionKey=key(row);
  const top=node('div','card-top'), identity=node('h2','agent-identity');
  identity.append(agentMark(row),node('span','agent-label',agentName(row)),node('span','on-label',' on '),node('span','host-name',hostName(row)));
  top.append(identity);
  const activity=row.activity_at ?? row.updated_at;
  const time=node('time','card-time',relative(activity)); time.dataset.at=activity; time.title='Last activity: '+new Date(activity*1000).toLocaleString()+' · Last report: '+new Date(row.updated_at*1000).toLocaleString();
  const project=node('div','project-line');project.append(node('span','project-name',row.project || row.topic || 'No project'),time);
  const label=statusName(row.effective_state), bottom=node('div','card-bottom');
  const detail=(!row.needs_you && !['blocked','working'].includes(label) && sessionDigest(row)?.sentences[0]) || saying(row);
  bottom.append(status(label));
  if (row.needs_you) {button.classList.add('asks');bottom.append(node('span','asks-label','Needs you'));}
  if (listeningLeft(row)) bottom.append(node('span','listening-label','Listening · '+duration(listeningLeft(row))));
  if (row.last_wake) {const wake=node('span','listening-label','Dashboard wake · '+relative(row.last_wake.at));wake.title=row.last_wake.activity;bottom.append(wake);}
  const used=sessionTokens(row.tokens);
  if (used) {const tag=node('span','session-tokens',used.short);tag.title='Tokens: '+used.long;bottom.append(tag);}
  bottom.append(node('span','session-id','#'+row.session.slice(0,8)));
  if (!grouped) button.append(top);
  button.classList.toggle('grouped-card',grouped);
  button.setAttribute('aria-label',agentName(row)+' on '+hostName(row)+': '+(row.project || 'Unassigned project')+' — '+(workTitle(row))+' — '+LABEL[label]+' — '+row.session.slice(0,8));
  button.append(project,node('h3','work-title',workTitle(row)));
  if (detail && detail!==workTitle(row)) button.append(node('p','card-step',detail));
  const changed=changesLine(row.changes);if(changed)button.append(changed);
  if (row.media) button.append(cardMedia(row.media));
  button.append(bottom);
  button.addEventListener('click',()=>openSession(row));
  const shell=node('div','card-shell'+(state.compose===key(row)?' composing':''));shell.dataset.composeKey=key(row);
  const frame=node('div','card-frame'), tools=node('div','card-tools');
  const archive=node('button','archive-button',row.archived_at?'Restore':'Archive');archive.type='button';
  archive.setAttribute('aria-label',(row.archived_at?'Restore':'Archive')+' session '+(row.project||row.session.slice(0,8)));
  archive.addEventListener('click',()=>archiveSession(row,!row.archived_at));tools.append(archive);
  if (takesInput(row)) tools.append(chatToggle(row));
  frame.append(button,tools);shell.append(frame);
  if (state.compose===key(row)) shell.append(composer(row));
  return shell;
}
let pendingArchive=null;
async function archiveSession(row, archived) {
  if (!storedToken()) {
    pendingArchive={row,archived};$('archive-token-status').textContent='Use the same token as session messaging.';
    $('archive-auth').showModal();$('archive-token').focus();return;
  }
  try {
    const response=await fetch(sessionPath(row)+'/archive',{method:'POST',cache:'no-store',signal:AbortSignal.timeout(8000),
      headers:{'Content-Type':'application/json','Authorization':'Bearer '+storedToken()},body:JSON.stringify({archived})});
    if (response.status===401) {storeToken('');return archiveSession(row,archived);}
    if (!response.ok) throw new Error(response.status===403?'Configure the server input token to archive sessions.':'Could not update session ('+response.status+').');
    state.lastArchived=archived?row:null;
    $('archive-notice').hidden=!archived;
    $('archive-notice-text').textContent='Session archived.';
    state.compose=null;await refresh();
  } catch(error) {$('error').textContent=error.message;$('error').hidden=false;}
}
$('archive-token-form').addEventListener('submit',event=>{
  event.preventDefault();const token=$('archive-token').value.trim();if (!token) return;
  storeToken(token);$('archive-token').value='';$('archive-auth').close();
  const pending=pendingArchive;pendingArchive=null;if(pending) archiveSession(pending.row,pending.archived);
});
$('archive-cancel').addEventListener('click',()=>$('archive-auth').close());
$('archive-undo').addEventListener('click',()=>{if(state.lastArchived) archiveSession(state.lastArchived,false);});
function chatToggle(row) {
  const listening=listeningLeft(row), queued=Number(row.queued_messages||0), toggle=node('button','chat-toggle'+(listening?' listening':''));
  toggle.type='button';toggle.setAttribute('aria-expanded',String(state.compose===key(row)));
  const label='Message '+agentName(row)+' on '+hostName(row)+(listening ? ' (listening, wakes immediately)' : '')+(queued ? ', '+queued+' queued' : '');
  toggle.setAttribute('aria-label',label);toggle.title=label;
  toggle.append(node('i','chat-icon'));
  if (queued) toggle.append(node('span','chat-badge',queued));
  toggle.addEventListener('click',event=>{event.stopPropagation();state.compose=state.compose===key(row)?null:key(row);render();
    if (state.compose) document.querySelector('.card-composer textarea, .card-composer input')?.focus();});
  return toggle;
}
// The host's runner resumes ended sessions (#18) when it has polled recently for this agent.
function hostResumes(row) {
  const runner=state.hosts?.find(host=>host.machine===row.machine)?.runner;
  return !!runner && Date.now()/1000-runner.seen_at<180 && (runner.resume_agents||[]).includes(row.agent);
}
const RESUME_REASONS = {session_open:'it is still open on its host but not listening, so answer it there',
  session_not_found:'the host no longer has this session', project_path_missing:'its folder is gone from the host',
  liveness_unknown:'the host could not tell whether it is still open', not_allowed:'the host does not resume this agent'};
function resumeRefusal(reason) {
  const code=String(reason||'').split(':')[0];
  return RESUME_REASONS[code] || (code==='launch_failed' ? 'the agent failed to start ('+String(reason).slice(15)+')' : code.replace(/_/g,' '));
}
function inputNote(row, enabled=true) {
  return !enabled ? 'Session input is disabled on this server.'
    : listeningLeft(row) ? 'Idle and listening: a message wakes it immediately.'
    : row.effective_state==='working' ? row.watched ? 'Working: the message is delivered when this turn ends.' : 'Working: the message arrives at its next tool call.'
    : row.resume_hold ? 'Not resumed: '+resumeRefusal(row.resume_hold.reason)+'. Sending again retries.'
    : hostResumes(row) && row.wake ? 'Sending resumes it on '+hostName(row)+'.'
    : wakeHelps(row) ? 'Wake is off: sending asks whether to wake it.'
    // Codex hooks cannot start a turn, so an idle Codex thread reads input when it next runs.
    : row.agent==='codex' && ACTIVE.includes(row.effective_state) ? 'Idle: Codex reads this when its next turn starts.'
    : ACTIVE.includes(row.effective_state) ? 'Not listening: the message waits until the session next runs.'
    : row.effective_state==='exited' ? 'Exited on its host: the message waits until it is resumed.'
    : 'Session has ended or lost contact: the message waits if it resumes.';
}
// Idle and ended sessions only see dashboard input unattended once wake is allowed; a working
// one reads it at its next tool call either way.
function wakeHelps(row) {
  return !row.wake && takesInput(row) && (row.watched || row.effective_state!=='working')
    && (ACTIVE.includes(row.effective_state) || hostResumes(row));
}
function askWake(row) {
  const dialog=$('wake-ask'), where=agentName(row)+' on '+hostName(row);
  $('wake-ask-text').textContent=ACTIVE.includes(row.effective_state)
    ? where+' is idle and not allowed to wake, so this message would wait until it next runs there. Allowing wake delivers it now, and later messages wake it too.'
    : where+' has ended. Allowing wake lets '+hostName(row)+' resume it for this message and later ones.';
  dialog.returnValue='';dialog.showModal();
  return new Promise(resolve=>dialog.addEventListener('close',()=>resolve(dialog.returnValue),{once:true}));
}
function setWake(row, enabled) {
  return fetch(sessionPath(row)+'/wake',{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+storedToken()},body:JSON.stringify({wake:enabled}),signal:AbortSignal.timeout(8000)});
}
function composer(row) {
  const id=key(row), box=node('form','card-composer');
  if (!storedToken()) {
    const input=node('input');input.type='password';input.autocomplete='off';input.placeholder="Paste the server's input token";input.setAttribute('aria-label','Input token');
    const save=node('button','send-button','Save');save.type='submit';box.append(input,save);
    box.addEventListener('submit',event=>{event.preventDefault();if(input.value.trim()){storeToken(input.value.trim());render();document.querySelector('.card-composer textarea')?.focus();}});
    return box;
  }
  const text=node('textarea');text.rows=2;text.maxLength=4000;text.placeholder='Message '+agentName(row)+'…';text.setAttribute('aria-label','Message');text.value=state.drafts[id]||'';
  const send=node('button','send-button','Send'), note=node('span','composer-note',state.sent?.[id] || inputNote(row));send.type='submit';
  const actions=node('div','composer-actions');actions.append(note,send);box.append(text,actions);
  text.addEventListener('input',()=>{state.drafts[id]=text.value;});
  text.addEventListener('keydown',event=>{
    if (event.key==='Escape') {text.blur();state.compose=null;render();}
    else if (event.key==='Enter' && !event.shiftKey && !event.isComposing) {event.preventDefault();box.requestSubmit();}
  });
  box.addEventListener('submit',async event=>{
    event.preventDefault();if (!text.value.trim()) return;
    send.disabled=true;note.textContent='Sending…';
    const result=await postMessage(row,text.value.trim());
    note.textContent=result.message;send.disabled=false;
    if (result.ok) {text.value='';delete state.drafts[id];state.sent={...state.sent,[id]:result.message};refresh();}
    else if (result.retoken) render();
  });
  return box;
}
async function postMessage(row, text) {
  // A composer keeps the row it rendered with; ask about wake from the board's latest copy.
  row=state.sessions.find(item=>key(item)===key(row)) || row;
  try {
    let woke=false;
    if (wakeHelps(row)) {
      const choice=await askWake(row);
      if (!choice) return {ok:false,message:'Not sent.'};
      if (choice==='wake') {
        const response=await setWake(row,true);
        if (response.status===401) { storeToken('');return {ok:false,retoken:true,message:'Token rejected. Paste it again.'}; }
        if (!response.ok) return {ok:false,message:'Not sent: could not allow wake ('+response.status+').'};
        woke=row.wake=true;
      }
    }
    const response=await fetch(sessionPath(row)+'/messages',{method:'POST',cache:'no-store',signal:AbortSignal.timeout(8000),
      headers:{'Content-Type':'application/json','Authorization':'Bearer '+storedToken()},body:JSON.stringify({text})});
    if (response.status===401) { storeToken('');return {ok:false,retoken:true,message:'Token rejected. Paste it again.'}; }
    if (response.status===403) return {ok:false,message:'Session input is disabled on this server.'};
    if (!response.ok) return {ok:false,message:'Not sent: the journal returned '+response.status+'.'};
    return {ok:true,message:woke ? 'Queued · wake allowed, waiting for the agent to accept it.' : 'Queued · waiting for the agent to accept it.'};
  } catch (error) { return {ok:false,message:'Not sent: '+error.message}; }
}
// A heartbeat with a status line says where the session stood, not that it was working.
function eventKind(event) { return event.kind!=='heartbeat' ? event.kind : event.data.needs_you ? 'needs you' : 'needs_you' in event.data ? 'turn done' : event.data.step ? 'update' : event.kind; }
function eventTone(event) { return 'needs_you' in event.data ? event.data.needs_you ? 'waiting' : 'other' : EVENT_STATE[event.kind] || ''; }
const EVENT_STATE={start:'working', progress:'working', heartbeat:'working', waiting:'waiting', blocked:'blocked', finished:'finished', stopped:'stopped', interrupted:'interrupted'};
function eventText(event) {
  const d=event.data;
  return d.outcome || d.blocker || d.step || d.goal || d.activity || (event.kind==='heartbeat' ? 'Session lease renewed' : 'Session state updated');
}
function eventRow(event) {
  const session=state.sessions.find(row=>key(row)===key(event));
  const identity={...session,agent:event.data.agent || session?.agent};
  const item=node('article','event '+agentClass(identity)), time=node('time','event-time',clock(event.at)), track=node('div','event-track');
  time.title=new Date(event.at*1000).toLocaleString(); track.append(node('i','status-dot '+eventTone(event)));
  const content=node('div','event-content'), heading=node('div','event-heading');
  const actor=node('span','event-actor');actor.append(agentMark(identity),node('span','agent-label',agentName(identity)),node('span','on-label',' on '),node('span','event-host',hostName(session || event.data)));
  heading.append(actor,node('span','project-name',event.data.project || session?.project || event.data.topic || session?.topic || 'No project'));
  heading.append(node('span','event-kind',eventKind(event).replaceAll('_',' ')));
  const button=node('button','event-detail',eventText(event)); button.type='button'; button.addEventListener('click',()=>openSession(event));
  content.append(heading,button);
  const task=session && workTitle(session);
  if (task && task!==button.textContent) content.append(node('div','event-meta',task));
  button.title='Open session #'+event.session.slice(0,8);
  item.append(time,track,content); return item;
}
function matchesSession(row) {
  if ($('host').value && row.machine!==$('host').value) return false;
  if ($('agent').value && row.agent!==$('agent').value) return false;
  const search=$('search').value.trim().toLowerCase();
  return !search || JSON.stringify(row).toLowerCase().includes(search) ||
    !!sessionDigest(row)?.sentences.some(line=>line.toLowerCase().includes(search));
}
function filteredSessions(seconds=$('period').value==='all' ? null : Number($('period').value)) {
  const since=seconds ? Date.now()/1000-seconds : 0, selected=$('project').value;
  return state.sessions.filter(row=>!row.project_hidden && row.updated_at>=since &&
    (!selected || [row.project,row.project_key,row.project_id].includes(selected)) && matchesSession(row));
}
const DAY=86400;
// Questions are shown from the sessions themselves, where they go away once answered.
function news(digest) {
  const clean=text=>text.trim().replace(/[.!?]+$/,'').toLowerCase();
  const seen=new Set([clean(digest.headline || '')]);
  return digest.bullets.filter(text=>{
    const line=clean(text);
    if (!line || /^needs you/.test(line) || seen.has(line)) return false;
    seen.add(line);return true;
  });
}
function count(n, one, many=one+'s') { return n+' '+(n===1 ? one : many); }
// A session belongs to exactly one group. A pending decision takes priority over its state.
const TODAY_GROUPS=[
  ['asks','Needs you'],['blocked','Blocked'],['working','Working'],['waiting','Waiting'],
  ['finished','Finished'],['inactive','Inactive']
];
function todayGroup(row) {
  if (row.needs_you) return 'asks';
  return (ACTIVE.includes(row.effective_state) || row.effective_state==='finished') ? row.effective_state : 'inactive';
}
function narrowed() { return !!($('host').value || $('agent').value || $('search').value.trim()); }
function todayOverview(rows, buckets) {
  const lead=node('header','today-overview');
  const controls=node('div','overview-controls');
  controls.setAttribute('role','group');controls.setAttribute('aria-label','Filter sessions by status');
  for (const [id,label] of [['all','All sessions'],...TODAY_GROUPS]) {
    const n=id==='all' ? rows.length : buckets[id].length;
    const option=node('button','overview-option '+id);
    option.type='button';option.id='overview-'+id;
    option.setAttribute('aria-pressed',String((state.todayFocus || 'all')===id));
    option.disabled=!n && id!=='all' && state.todayFocus!==id;
    option.append(node('strong','',String(n)),node('span','',label));
    option.addEventListener('click',()=>{
      state.todayFocus=state.todayFocus===id || id==='all' ? '' : id;
      route();render();
    });
    controls.append(option);
  }
  lead.append(node('h2','','Last 24 hours'),controls);return lead;
}
function ago(at, className) { const time=node('time',className,relative(at));time.dataset.at=at;time.title=new Date(at*1000).toLocaleString();return time; }
// One session as one line: what it says first, who and where after it.
function liveRow(row, tone) {
  const button=node('button','live-row '+tone+' '+agentClass(row));button.type='button';button.dataset.sessionKey=key(row);
  const title=workTitle(row), latest=saying(row);
  const summary=['waiting','finished','inactive'].includes(tone) && sessionDigest(row)?.sentences[0];
  const said=summary || (latest && latest!=='awaiting input' ? latest : title);
  const meta=node('span','live-meta');
  meta.append(agentMark(row),node('span','agent-label',agentName(row)),document.createTextNode(' on '+hostName(row)));
  if (tone==='inactive') meta.append(node('span','live-part',LABEL[statusName(row.effective_state)]));
  for (const part of [row.project || row.topic, !summary && said!==title && title!==(row.project || row.topic) ? title : '']) if (part) meta.append(node('span','live-part',part));
  button.append(node('i','status-dot '+(tone==='asks' ? 'waiting' : tone)),node('span','live-said',said),ago(row.activity_at ?? row.updated_at,'live-time'),meta);
  button.addEventListener('click',()=>openSession(row));
  return button;
}
function liveSection(title, rows, tone, limit=Infinity) {
  const section=node('section','today-section '+tone);
  const heading=node('h3','today-heading',title);
  heading.append(node('span','today-count',rows.length));section.append(heading);
  const list=node('div','live-list');rows.slice(0,limit).forEach(row=>list.append(liveRow(row,tone)));section.append(list);
  if (rows.length>limit) {
    const more=fold('today-'+tone,count(rows.length-limit,'more','more')), rest=node('div','live-list');
    rows.slice(limit).forEach(row=>rest.append(liveRow(row,tone)));more.append(rest);section.append(more);
  }
  return section;
}
// What the last day brought, per project, and per agent for work outside any project.
function dayGroups(rows) {
  const groups=new Map();
  for (const row of rows) {
    const project=row.project_key, id=project || 'agent:'+row.machine+'/'+row.agent;
    if (!project && !row.agent) continue;
    if (!groups.has(id)) {
      const digest=!narrowed() && (project ? digestFor('projects',d=>d.id===project)
        : digestFor('agents',d=>d.machine===row.machine && d.agent===row.agent));
      groups.set(id,{id,project,rows:[],digest});
    }
    groups.get(id).rows.push(row);
  }
  for (const group of groups.values()) {
    const said=[...new Set(group.rows.filter(row=>row.goal).map(row=>row.goal))];
    group.at=Math.max(...group.rows.map(row=>row.activity_at ?? row.updated_at));
    group.headline=group.digest?.headline || said[0] || workTitle(group.rows[0]);
    group.bullets=group.digest ? news(group.digest) : said.slice(1,4);
  }
  return [...groups.values()].filter(group=>group.headline).sort((a,b)=>b.at-a.at);
}
function dayEntry(group) {
  const first=group.rows[0], entry=node('article','day-entry'), top=node('header','day-top');
  const open=node('button','day-name'+(group.project ? '' : ' '+agentClass(first)));open.type='button';
  if (group.project) open.textContent=first.project || 'Project';
  else open.append(node('span','agent-label',agentName(first)),document.createTextNode(' on '+hostName(first)));
  open.addEventListener('click',()=>{
    state.drilled={host:$('host').value,agent:$('agent').value,project:$('project').value,period:$('period').value};
    $('period').value=String(DAY);
    if (group.project) {$('project').value=group.project;state.view='projects';}
    else {$('host').value=first.machine || '';$('agent').value=first.agent;state.view='now';}
    filtersChanged();loadHistory();scrollTo(0,0);
  });
  top.append(open);
  if (group.rows.some(row=>row.effective_state==='working')) {
    const dot=node('i','status-dot working');dot.title='Work in progress';top.append(dot);
  }
  top.append(ago(group.at,'live-time'));entry.append(top,node('p','day-headline',group.headline));
  if (group.bullets.length) {const list=node('ul','day-bullets');group.bullets.forEach(text=>list.append(node('li','',text)));entry.append(list);}
  const sources=fold('sources-'+group.id,count(group.rows.length,'session'),'source-list');
  sources.querySelector('summary').setAttribute('aria-label',count(group.rows.length,'session')+' · '+open.textContent);
  for (const row of group.rows) {
    const link=node('button','source-row');link.type='button';link.dataset.sessionKey=key(row);
    link.append(node('span','',workTitle(row)),row.needs_you ? node('span','asks-label','Needs you') : status(row.effective_state));
    link.addEventListener('click',()=>openSession(row));sources.append(link);
  }
  entry.append(sources);
  return entry;
}
function todayView(container,rows) {
  const order=(a,b)=>(b.activity_at ?? b.updated_at)-(a.activity_at ?? a.updated_at);
  rows.sort(order);
  const buckets=Object.fromEntries(TODAY_GROUPS.map(([id])=>[id,[]]));
  rows.forEach(row=>buckets[todayGroup(row)].push(row));
  container.append(todayOverview(rows,buckets));
  if (state.todayFocus) {
    const focus=buckets[state.todayFocus], title=TODAY_GROUPS.find(([id])=>id===state.todayFocus)[1];
    if (focus.length) container.append(liveSection(title,focus,state.todayFocus));
    else container.append(empty('No sessions in this group','Choose All sessions to return to the overview.'));
    return;
  }
  if (!rows.length) {
    container.append(empty('No sessions in the last 24 hours',narrowed() || $('project').value ? 'Clear filters to see all recent sessions.' : 'Open the Board and choose a longer time period to review older work.'));
    return;
  }
  if (buckets.asks.length) container.append(liveSection('Needs your input',buckets.asks,'asks'));
  const columns=node('div','today-columns'), now=node('div','today-now'), day=node('section','today-section today-day');
  for (const [id,title] of [['blocked','Blocked'],['working','Working now'],['waiting','Waiting · no reply requested'],['finished','Finished']]) {
    if (buckets[id].length) now.append(liveSection(title,buckets[id],id,id==='blocked' ? Infinity : 5));
  }
  if (buckets.inactive.length) {
    const inactive=fold('inactive-today','Inactive · '+buckets.inactive.length,'inactive-list',!now.childElementCount);
    buckets.inactive.forEach(row=>inactive.append(liveRow(row,'inactive')));now.append(inactive);
  }
  const groups=dayGroups(rows);
  if (groups.length) {
    day.append(node('h3','today-heading',narrowed() ? 'Matching work' : 'Work by project'));
    groups.slice(0,8).forEach(group=>day.append(dayEntry(group)));
    if (groups.length>8) {
      const more=fold('today-day',count(groups.length-8,'more','more'));
      groups.slice(8).forEach(group=>more.append(dayEntry(group)));day.append(more);
    }
  }
  if (now.childElementCount) columns.append(now);
  if (day.childElementCount) columns.append(day);
  columns.classList.toggle('single',columns.childElementCount<2);
  container.append(columns);
  const shown=filteredMedia(DAY).filter(([,row])=>!row.archived_at);
  if (shown.length) {
    const section=node('section','today-section today-media'), heading=node('h3','today-heading','Shown in the last 24 hours');
    heading.append(node('span','today-count',shown.length));section.append(heading);
    const strip=node('div','media-strip');shown.slice(0,8).forEach(([item,row])=>strip.append(mediaTile(item,row)));section.append(strip);
    if (shown.length>8) {const all=node('button','text-button','See all '+shown.length+' →');all.type='button';all.addEventListener('click',()=>{state.view='media';$('period').value=String(DAY);filtersChanged();scrollTo(0,0);});section.append(all);}
    container.append(section);
  }
}
function projectDigest(project) {
  const digest=!narrowed() && digestFor('projects',d=>d.id===project.id);
  if (!digest) return null;
  const box=node('div','project-digest');box.append(node('h3','digest-label','Last 24 hours'),node('p','day-headline',digest.headline));
  const list=node('ul','day-bullets');news(digest).forEach(text=>list.append(node('li','',text)));box.append(list);
  return box;
}
function projectView(container) {
  const selected=$('project').value, period=$('period').value;
  const since=period==='all' ? 0 : Date.now()/1000-Number(period);
  const groups=(state.projects||[]).filter(p=>!selected || p.id===selected || p.name===selected)
    .map(p=>({...p,sessions:p.sessions.filter(matchesSession)}))
    .filter(p=>!narrowed() || p.sessions.length);
  $('result-count').textContent=count(groups.length,'project');$('load-more').hidden=true;
  for(const project of groups) {
    const section=node('section','project-summary');
    const head=node('header','project-top');
    head.append(node('h2','',project.name+(project.hidden?' · Hidden':'')));
    if (!selected) {
      const open=node('button','text-button','Open project →');open.type='button';
      open.setAttribute('aria-label','Open project '+project.name);
      open.addEventListener('click',()=>{$('project').value=project.id;filtersChanged();scrollTo(0,0);});head.append(open);
    }
    section.append(head);
    const rows=project.sessions, recent=rows.filter(row=>!row.archived_at && row.updated_at>=since);
    const stats=node('p','project-stats');
    const horizon=period==='all' ? '' : ' in '+$('period').selectedOptions[0].textContent;
    stats.append(node('span','',count(recent.length,'session')+horizon));
    for (const [id,label] of TODAY_GROUPS) {
      if (!['asks','blocked','working'].includes(id)) continue;
      const n=recent.filter(row=>todayGroup(row)===id).length;
      if (n) stats.append(node('span','stat-'+id,n+' '+(id==='asks' && n>1 ? 'need you' : label.toLowerCase())));
    }
    if (project.last_activity && !narrowed()) {
      const last=node('span','','Last activity ');last.append(ago(project.last_activity,'project-age'));stats.append(last);
    }
    section.append(stats);
    const digest=projectDigest(project);if(digest)section.append(digest);
    const totals=project.tokens || {}, number=n=>Number(n||0).toLocaleString();
    const info=fold('project-info-'+project.id,'Usage and hosts','project-info');
    info.append(node('p','project-meta','Project tokens · '+$('period').selectedOptions[0].textContent+' · '+number(totals.input)+' input · '+number(totals.cached)+' cached · '+number(totals.output)+' output'));
    for(const host of project.hosts) info.append(node('p','project-meta',host.machine+' · '+(host.checkouts.map(c=>[c.worktree || 'Main checkout',c.branch].filter(Boolean).join(' / ')).join(', ') || 'Legacy reports')+' · '+(host.allowed_agents.length?'Starts: '+host.allowed_agents.map(a=>agentName({agent:a})).join(', '):'Session starts disabled')));
    section.append(info);
    if(selected) {
      const form=node('form','project-editor');
      const name=node('input');name.value=project.name;name.maxLength=120;name.setAttribute('aria-label','Project name');
      const hidden=node('input');hidden.type='checkbox';hidden.checked=project.hidden;
      const hiddenLabel=node('label','');hiddenLabel.append(hidden,document.createTextNode(' Hide from board'));
      const merge=node('select');merge.setAttribute('aria-label','Merge into project');merge.append(new Option('Keep separate',''),...(state.projects||[]).filter(p=>p.id!==project.id).map(p=>new Option('Merge into '+p.name,p.id)));
      const token=node('input');token.type='password';token.autocomplete='off';token.placeholder='Input token';token.setAttribute('aria-label','Project input token');token.hidden=!!storedToken();
      const save=node('button','filter-pill','Save project');save.type='submit';
      const status=node('p','project-meta');status.setAttribute('role','status');
      form.append(name,hiddenLabel,merge,token,save,status);
      form.addEventListener('submit',async event=>{
        event.preventDefault();if(token.value){storeToken(token.value);token.value='';}
        if(!storedToken()){token.hidden=false;status.textContent='Enter the input token to save changes.';return;}
        const patch={name:name.value.trim(),hidden:hidden.checked};if(merge.value)patch.merge_into=merge.value;
        save.disabled=true;form.dataset.saving='true';
        try {
          const response=await fetch('/projects/'+encodeURIComponent(project.id),{method:'POST',headers:{'Content-Type':'application/json','Authorization':'Bearer '+storedToken()},body:JSON.stringify(patch),signal:AbortSignal.timeout(8000)});
          if(!response.ok){if(response.status===401){storeToken('');token.hidden=false;}throw Error('Could not save project ('+response.status+').');}
          if(patch.merge_into)$('project').value=patch.merge_into;
          await refresh();
        } catch(error){status.textContent=error.message;}
        finally{save.disabled=false;delete form.dataset.saving;}
      });
      const settings=fold('project-edit-'+project.id,'Project settings','project-info');
      settings.append(form);section.append(settings);
      const grid=items=>{
        const sessions=node('div','quiet-grid');
        items.sort((a,b)=>Number(!!b.needs_you)-Number(!!a.needs_you) || sessionOrder(a,b)).forEach(row=>sessions.append(card(row)));
        return sessions;
      };
      if (recent.length) section.append(grid(recent));
      const older=rows.filter(row=>row.archived_at || row.updated_at<since);
      if (older.length) {
        const history=fold('project-history-'+project.id,'Older or archived · '+older.length,'project-info');
        history.append(grid(older));section.append(history);
      }
    }
    container.append(section);
  }
  if(!groups.length)container.append(narrowed() ? empty('No matching projects','Clear filters to see all projects.') : empty('No projects reported','Projects appear when an agent reports from a git checkout.'));
}
// What a host's runner offers to start (#19): only while it is polling for jobs.
function startOffers(machine) {
  const runner=state.hosts?.find(host=>host.machine===machine)?.runner;
  return runner && Date.now()/1000-runner.seen_at<180 ? runner.starts||[] : [];
}
const START_REASONS = {not_allowed:'the host does not allow this project and agent', no_executor:'the host cannot start this agent',
  project_path_missing:'the project folder is gone from the host', launch_timeout:'the agent did not start in time',
  bad_permission_mode:'the host permission mode is not allowed', bad_sandbox:'the host sandbox is not allowed',
  worktree_setup_failed:'the host could not create a worktree'};
function startNote(job) {
  if (!job) return 'Starts on this host in its own worktree unless you untick it.';
  const code=String(job.detail||'').split(':')[0];
  return job.status==='queued' ? 'Queued · waiting for the host to pick it up.'
    : job.status==='claimed' ? 'Starting on the host…'
    : job.status==='refused' ? 'Not started: '+(START_REASONS[code] || (code==='launch_failed' ? 'the agent failed to start ('+String(job.detail).slice(15)+')' : code.replace(/_/g,' ')))+'.'
    : job.status==='lost' ? 'The host has not picked it up yet. It starts when the host polls again.'
    : 'Started'+(job.detail ? ' ('+job.detail+')' : '')+'. It appears here once it reports.';
}
async function watchJob(machine, id) {
  for (let tries=0; tries<60; tries++) {
    await new Promise(resolve=>setTimeout(resolve,2000));
    try {
      const job=(await api('/hosts/'+encodeURIComponent(machine)+'/jobs')).jobs.find(job=>job.id===id);
      if (!job || state.startJobs[machine]?.id!==id) return;
      state.startJobs[machine]=job;render();
      if (!['queued','claimed'].includes(job.status)) return;
    } catch {}
  }
  if (state.startJobs[machine]?.id===id) {state.startJobs[machine]={...state.startJobs[machine],status:'lost'};render();}
}
function newSessionForm(machine, offers) {
  const box=node('form','card-composer new-session');box.dataset.machine=machine;
  if (!storedToken()) {
    const input=node('input');input.type='password';input.autocomplete='off';input.placeholder="Paste the server's input token";input.setAttribute('aria-label','Input token');
    const save=node('button','send-button','Save');save.type='submit';box.append(input,save);
    // Blur first: render() leaves a focused composer alone, which would keep this token form up.
    box.addEventListener('submit',event=>{event.preventDefault();if(input.value.trim()){storeToken(input.value.trim());input.blur();render();
      document.querySelector('.new-session textarea')?.focus();}});
    return box;
  }
  const draft=state.startDraft[machine] ||= {project:offers[0].project, agent:'', prompt:'', worktree:true};
  if (!offers.some(offer=>offer.project===draft.project)) draft.project=offers[0].project;
  const project=node('select');project.setAttribute('aria-label','Project');
  project.append(...offers.map(offer=>new Option(offer.project,offer.project)));project.value=draft.project;
  const agent=node('select');agent.setAttribute('aria-label','Agent');
  const agents=()=>offers.find(offer=>offer.project===project.value).agents;
  const fillAgents=()=>{agent.replaceChildren(...agents().map(a=>new Option(agentName({agent:a}),a)));agent.value=agents().includes(draft.agent)?draft.agent:agents()[0];draft.agent=agent.value;};
  fillAgents();
  const text=node('textarea');text.rows=3;text.maxLength=4000;text.placeholder='What should it work on?';text.setAttribute('aria-label','Prompt');text.value=draft.prompt;
  const worktree=node('input');worktree.type='checkbox';worktree.checked=draft.worktree;
  const worktreeLabel=node('label','check-label');worktreeLabel.append(worktree,document.createTextNode('Own worktree'));
  const choices=node('div','new-session-choices');choices.append(project,agent,worktreeLabel);
  const start=node('button','send-button','Start'), note=node('span','composer-note',startNote(state.startJobs[machine]));start.type='submit';
  note.setAttribute('role','status');
  const actions=node('div','composer-actions');actions.append(note,start);box.append(choices,text,actions);
  project.addEventListener('change',()=>{draft.project=project.value;fillAgents();});
  agent.addEventListener('change',()=>{draft.agent=agent.value;});
  worktree.addEventListener('change',()=>{draft.worktree=worktree.checked;});
  text.addEventListener('input',()=>{draft.prompt=text.value;});
  box.addEventListener('keydown',event=>{if(event.key==='Escape'){state.starting=null;render();}});
  text.addEventListener('keydown',event=>{if(event.key==='Enter' && (event.metaKey||event.ctrlKey)){event.preventDefault();box.requestSubmit();}});
  box.addEventListener('submit',async event=>{
    event.preventDefault();if (!text.value.trim()) {text.focus();return;}
    start.disabled=true;note.textContent='Sending…';
    try {
      const response=await fetch('/hosts/'+encodeURIComponent(machine)+'/jobs',{method:'POST',cache:'no-store',signal:AbortSignal.timeout(8000),
        headers:{'Content-Type':'application/json','Authorization':'Bearer '+storedToken()},
        body:JSON.stringify({agent:agent.value,project:project.value,prompt:text.value.trim(),worktree:worktree.checked})});
      if (response.status===401) {storeToken('');render();return;}
      if (!response.ok) throw new Error(response.status===403 ? 'Session starts are disabled on this server.' : 'Not started: the journal returned '+response.status+'.');
      const job=(await response.json()).job;
      state.startJobs[machine]=job;draft.prompt='';render();watchJob(machine,job.id);
    } catch(error) {note.textContent=error.message;start.disabled=false;}
  });
  return box;
}
function hostGroups(rows, startable=[]) {
  const fragment=document.createDocumentFragment();
  const hosts=new Map();
  for (const row of rows) {const host=hostName(row);if(!hosts.has(host)) hosts.set(host,[]);hosts.get(host).push(row);}
  for (const machine of startable) if (!hosts.has(machine)) hosts.set(machine,[]);
  // Hosts with something live come first; within each half they keep their place.
  const idle=rows=>!rows.some(row=>row.needs_you || ACTIVE.includes(row.effective_state));
  for (const [host,sessions] of [...hosts].sort(([a,rowsA],[b,rowsB])=>idle(rowsA)-idle(rowsB) || a.localeCompare(b))) {
    const section=node('section','host-group'), heading=node('div','host-heading');
    const title=node('h2','host-title'), icon=hostIcon(hostKind(sessions.length ? sessions : state.sessions.filter(row=>row.machine===host)));
    if (icon) title.append(icon);
    title.append(document.createTextNode(host));
    const sync=state.hosts?.find(row=>row.machine===host);
    if (sync && (sync.ok===0 || sync.behind)) {
      const badge=node('span','host-sync-warning',sync.ok===0 ? 'Sync failed' : 'Hooks behind');
      badge.title=sync.error || 'Waiting for this host to sync the deployed revision';title.append(badge);
    }
    heading.append(title,node('span','host-count',sessions.filter(row=>ACTIVE.includes(row.effective_state)).length+' live · '+sessions.filter(row=>!ACTIVE.includes(row.effective_state)).length+' recent'));
    const offers=startOffers(host);
    if (offers.length) {
      const toggle=node('button','filter-pill new-session-toggle','New session');toggle.type='button';
      toggle.setAttribute('aria-expanded',String(state.starting===host));toggle.setAttribute('aria-label','New session on '+host);
      toggle.addEventListener('click',()=>{state.starting=state.starting===host?null:host;render();
        if (state.starting) document.querySelector('.new-session textarea, .new-session input')?.focus();});
      heading.append(toggle);
    }
    section.append(heading);
    if (offers.length && state.starting===host) section.append(newSessionForm(host,offers));
    const columns=node('div','agent-columns'), agents=new Map();
    for (const row of sessions) {const name=agentName(row);if(!agents.has(name)) agents.set(name,[]);agents.get(name).push(row);}
    for (const [name,items] of [...agents].sort(agentOrder)) {
      const digest=digestFor('agents',d=>d.machine===host && d.agent===items[0].agent);
      // Ended work steps back, unless it is what was asked for.
      const searching=state.filter || $('search').value.trim(), current=row=>searching || row.needs_you || ACTIVE.includes(row.effective_state);
      const shown=items.sort(sessionOrder).filter(current), ended=items.filter(row=>!current(row)), id='ended-'+host+'/'+name;
      const label=node('div','agent-group-heading');label.append(agentMark(items[0]),node('h3','',name),node('span','agent-count',shown.length ? items.length : ended.length+' ended'));
      const gist=digest?.headline && !$('project').value && !$('search').value.trim() && !state.filter ? node('p','agent-digest','24h · '+digest.headline) : '';
      const group=shown.length ? node('section','agent-group '+agentClass(items[0])) : fold(id,'','agent-group quiet '+agentClass(items[0]));
      if (shown.length) {
        group.append(label,gist,...shown.map(row=>card(row,true)));
        if (ended.length) {const box=fold(id,ended.length+' ended','ended');ended.forEach(row=>box.append(card(row,true)));group.append(box);}
      } else {group.querySelector('summary').append(label,gist);ended.forEach(row=>group.append(card(row,true)));}
      columns.append(group);
    }
    section.append(columns);fragment.append(section);
  }
  return fragment;
}
function render() {
  const boardRows=filteredSessions().filter(s=>!s.archived_at);
  const counts=Object.fromEntries(ACTIVE.map(value=>[value,boardRows.filter(s=>s.effective_state===value).length]));
  for (const value of ACTIVE) $('count-'+value).textContent=counts[value];
  $('live-badge').textContent=boardRows.filter(row=>ACTIVE.includes(row.effective_state)).length;
  document.querySelectorAll('button[data-view]').forEach(button=>{button.classList.toggle('selected',button.dataset.view===state.view);button.setAttribute('aria-current',button.dataset.view===state.view ? 'page' : 'false');});
  document.querySelectorAll('[data-state]').forEach(button=>{button.classList.toggle('active',button.dataset.state===state.filter);button.setAttribute('aria-pressed',String(button.dataset.state===state.filter));button.setAttribute('aria-label',LABEL[button.dataset.state]+': '+counts[button.dataset.state]);button.title=LABEL[button.dataset.state];});
  document.body.dataset.view=state.view;
  const todayRows=filteredSessions(DAY).filter(row=>!row.archived_at);
  const asking=todayRows.filter(row=>row.needs_you).length;
  $('needs-badge').textContent=asking;$('needs-badge').hidden=!asking;$('needs-badge').setAttribute('aria-label',count(asking,'session')+' waiting for your answer');
  document.title=(asking ? '('+asking+') ' : '')+'Axon';
  $('resume-live').hidden=!(state.view==='timeline' && state.events.length>PAGE);
  $('clear-state').hidden=!state.filter || state.view!=='now';
  $('heartbeat-control').hidden=state.view!=='timeline';
  $('lifecycle-control').hidden=state.view!=='timeline';
  $('filter-context').hidden=!(narrowed() || $('project').value);
  const context=['host','agent','project'].filter(id=>$(id).value).map(id=>$(id).selectedOptions[0].textContent);
  if ($('search').value.trim()) context.push('“'+$('search').value.trim()+'”');
  $('filter-description').textContent=context.join(' · ');
  $('nav-search').classList.toggle('has-query',!!$('search').value.trim());
  $('page-title').textContent=state.view==='today' ? 'Today' : state.view==='now' ? 'Live board' : state.view==='projects' ? 'Projects' : state.view==='media' ? 'Media' : 'Timeline';
  $('page-subtitle').textContent=state.view==='today' ? 'What needs you, what is running, what got done.' : state.view==='now' ? 'Hosts → agents → work.' : state.view==='projects' ? 'Repositories, worktrees and activity across hosts.' : state.view==='media' ? 'What agents shared and what they last saw.' : 'Reported work, across hosts, agents and projects.';
  $('result-count').hidden=state.view==='now';
  document.querySelector('.section-heading').hidden=state.view==='today' || state.view==='now' && !state.filter;
  const container=$('activity');container.classList.toggle('board',state.view==='now');
  const activeElement=document.activeElement;
  const focused=activeElement?.dataset?.sessionKey;
  const fromSources=activeElement?.classList.contains('source-row');
  const focusedControl=activeElement?.id?.startsWith('overview-') ? activeElement.id : null;
  const focusedFold=activeElement?.matches('summary') && activeElement.parentElement.dataset.fold;
  if (['now','projects'].includes(state.view) && document.activeElement?.closest?.('.card-composer')) return; // never wipe a draft mid-typing
  if (document.activeElement?.closest?.('.project-editor:not([data-saving])')) return;
  container.replaceChildren();
  if (state.view==='today') {
    todayView(container,todayRows);$('load-more').hidden=true;
  } else if (state.view==='now') {
    const archived=filteredSessions().filter(row=>row.archived_at);
    let rows=filteredSessions().filter(row=>!row.archived_at);
    if (state.filter) rows=rows.filter(row=>row.effective_state===state.filter);
    const active=rows.filter(row=>ACTIVE.includes(row.effective_state)), visible=rows.sort(boardOrder);
    $('result-count').textContent=active.length+' live · '+(visible.length-active.length)+' recent';
    // A host that can start sessions stays on the board even when nothing is running there.
    const startable=state.filter || $('search').value.trim() ? [] : (state.hosts||[]).map(host=>host.machine)
      .filter(machine=>startOffers(machine).length && (!$('host').value || machine===$('host').value));
    container.append(hostGroups(visible,startable));
    if (!visible.length && !startable.length) container.append(empty('Nothing in this view','Change your filters, or let an agent report its next bit of work.'));
    if (archived.length) {
      const section=node('details','quiet-group archived-group');section.open=!!state.archivedOpen;
      section.addEventListener('toggle',()=>{state.archivedOpen=section.open;});
      section.append(node('summary','','Archived · '+archived.length));
      const grid=node('div','quiet-grid');archived.forEach(row=>grid.append(card(row)));section.append(grid);container.append(section);
    }
    $('load-more').hidden=true;
  } else if(state.view==='projects') {
    projectView(container);
  } else if(state.view==='media') {
    mediaView(container);$('load-more').hidden=true;
  } else {
    $('result-count').textContent=state.events.length+' events';
    let day='';
    for (const event of state.events) {
      const next=date(event.at);
      if (day!==next) {day=next;container.append(node('div','day-heading',day));}
      container.append(eventRow(event));
    }
    if (!state.events.length && state.eventsLoading) container.append(empty('Loading activity…','Fetching reported events.'));
    else if (!state.events.length) container.append(empty('A quiet stretch','No reported events match these filters. Heartbeats are hidden by default.'));
    $('load-more').hidden=!state.more;
  }
  if (focusedControl) $(focusedControl)?.focus({preventScroll:true});
  if (focusedFold) [...container.querySelectorAll('details[data-fold]')].find(el=>el.dataset.fold===focusedFold)?.querySelector('summary').focus({preventScroll:true});
  if (focused) [...container.querySelectorAll(fromSources ? '.source-row' : '[data-session-key]')].find(el=>el.dataset.sessionKey===focused)?.focus({preventScroll:true});
}
function timelineParams(extra={}) {
  const params=query({order:'desc',limit:String(PAGE),...extra});
  // Meaningful events include the heartbeats that carry a status line; bare ones only ever show with the details.
  if (!$('raw-events').checked) params.set('meaningful','1');
  else if (!$('heartbeats').checked) params.set('exclude_kind','heartbeat');
  return params;
}
async function refresh() {
  const request=++state.request;
  state.refreshing=true;state.refreshAgain=false;
  try {
    const since=$('period').value==='all'?0:Math.floor(Date.now()/1000-Number($('period').value));
    const [sessions, events, resources, hosts, projects, digests, media] = await Promise.all([api('/sessions'),state.view==='timeline' ? api('/events',timelineParams()) : Promise.resolve(null),api('/resources').catch(()=>null),api('/hosts').catch(()=>null),api('/projects',new URLSearchParams({since:String(since)})).catch(()=>null),api('/digests').catch(()=>null),
      ['today','media'].includes(state.view) ? api('/media',new URLSearchParams({since:String(state.view==='today' ? Math.floor(Date.now()/1000-DAY) : since),limit:'500'})).catch(()=>null) : Promise.resolve(null)]);
    if (request!==state.request) return;
    state.sessions=sessions.sessions;
    if(hosts) state.hosts=hosts.hosts;
    if(projects) state.projects=projects.projects;
    if(digests) state.digests=digests;
    if(media) state.media=media.media;
    if(resources) state.resources=resources.resources;
    renderResources(state.resources);
    if (!state.historyAt) loadHistory();
    options('host',state.sessions.map(s=>s.machine),'All hosts'); projectOptions(); options('agent',state.sessions.map(s=>s.agent),'All agents');sizeFilterLabels();
    if (events) { state.eventsLoading=false;state.events=events.events;state.before=events.next_before;state.more=events.events.length===PAGE; }
    state.synced=Date.now(); $('error').hidden=true; $('sync-dot').classList.remove('offline'); $('sync-status').textContent=state.live ? 'Live' : 'Polling · just synced';
    render(); route();
    if (state.selected) await loadDetail(false);
  } catch (error) {
    if (request!==state.request) return;
    $('error').textContent='Connection interrupted. '+error.message+' Showing cached activity where available; retrying automatically.';
    $('error').hidden=false; $('sync-dot').classList.add('offline'); $('sync-status').textContent='Disconnected';
  } finally {
    if (request===state.request) {
      state.refreshing=false;
      if (state.refreshAgain) backgroundRefresh();
    }
  }
}
// Changes that arrive during a refresh share one follow-up: restarting it each time would keep a busy
// journal from ever finishing one.
function backgroundRefresh() {
  if (document.hidden || historyPaused()) return;
  if (state.refreshing) state.refreshAgain=true;
  else refresh();
}
async function loadMore() {
  $('load-more').disabled=true;
  try {
    const request=state.request, data=await api('/events',timelineParams({before:String(state.before)}));
    if (request!==state.request) return;
    state.events.push(...data.events);state.before=data.next_before;state.more=data.events.length===PAGE;
    render();$('sync-status').textContent='History paused';
  } catch (error) { $('error').textContent='Could not load earlier events. '+error.message;$('error').hidden=false; }
  finally { $('load-more').disabled=false; }
}
function evidence(values) {
  const list=node('ul','evidence');
  for (const value of values || []) {
    const li=node('li'); let url;
    try { url=new URL(value); } catch {}
    if (url && ['https:','http:'].includes(url.protocol)) {
      const link=node('a','',value);link.href=url.href;link.target='_blank';link.rel='noopener noreferrer';li.append(link);
    } else li.textContent=value;
    list.append(li);
  }
  return list;
}
function detailSection(title,text) {
  const section=node('section','detail-section');section.append(node('h3','',title),node('p','',text));return section;
}
function chatEvent(event, row, first) {
  const identity={agent:event.data.agent || row.agent}, item=node('article','chat-item '+agentClass(identity));
  if (first) item.append(node('span','chat-sender',agentName(identity)));
  const bubble=node('div','chat-bubble tone-'+(eventTone(event) || 'other'));bubble.append(node('p','chat-text',eventText(event)));
  if (event.data.evidence?.length) bubble.append(evidence(event.data.evidence));
  const time=node('time','',clock(event.at));time.title=new Date(event.at*1000).toLocaleString();
  const meta=node('span','chat-meta',['progress','update','heartbeat'].includes(eventKind(event)) ? '' : eventKind(event).replaceAll('_',' ')+' · ');meta.append(time);
  item.append(bubble,meta);return item;
}
// With the conversation itself shared, status reports become quiet lines between the messages.
function chatStatus(event) {
  const line=node('div','chat-status'),time=node('time','',clock(event.at));time.title=new Date(event.at*1000).toLocaleString();
  line.append(node('i','status-dot '+eventTone(event)),node('span','',eventKind(event).replaceAll('_',' ')+' · '+eventText(event)),time);
  return line;
}
function chatSaid(entry, row, first) {
  const mine=entry.role==='user', identity={agent:row.agent}, item=node('article','chat-item '+(mine ? 'mine delivered' : agentClass(identity)));
  if (first) item.append(node('span','chat-sender',mine ? 'You' : agentName(identity)));
  const bubble=node('div','chat-bubble');bubble.append(node('p','chat-text',entry.text));
  const time=node('time','chat-meta',clock(entry.at));time.title=new Date(entry.at*1000).toLocaleString();
  item.append(bubble,time);return item;
}
function chatMedia(entry, row, first) {
  const identity={agent:row.agent}, item=node('article','chat-item '+agentClass(identity));
  if (first) item.append(node('span','chat-sender',agentName(identity)));
  const bubble=node('div','chat-bubble chat-media-bubble');bubble.append(mediaLink(entry,'chat-media'));
  if (entry.caption || entry.name) bubble.append(node('p','chat-text',mediaLabel(entry)));
  const time=node('time','chat-meta',(entry.kind==='screenshot' ? 'seen' : 'shared')+' · '+clock(entry.at));time.title=new Date(entry.at*1000).toLocaleString();
  item.append(bubble,time);return item;
}
function chatMessage(message, first) {
  const item=node('article','chat-item mine'+(message.delivered_at?' delivered':''));
  if (first) item.append(node('span','chat-sender','You'));
  const bubble=node('div','chat-bubble');bubble.append(node('p','chat-text',message.text));
  item.append(bubble,node('span','chat-meta',clock(message.at)+' · '+(message.wake_warning ? 'Queued in Codex · automatic wake failed' : message.delivered_at ? 'Accepted by agent '+clock(message.delivered_at) : 'Queued')));
  return item;
}
// The words a status event added, as opposed to the session's name or a lease tick that carries none.
function statusWords(event) {
  const data=event.data||{};
  return data.outcome ? 'Outcome: '+data.outcome : data.blocker ? 'Blocked: '+data.blocker : data.step||'';
}
function chatLog(row) {
  const log=node('section','chat-log');log.setAttribute('aria-label','Session conversation');
  if (state.detailMore) {const button=node('button','load-more','Load earlier activity');button.addEventListener('click',()=>loadDetail(true));log.append(button);}
  // Until history is fully paged in, older messages would sit in an empty stretch of the log.
  const oldest=state.detailMore && state.detailEvents.length ? state.detailEvents.at(-1).at : -Infinity;
  const spoken=state.detailTranscript.length>0;
  const items=[...state.detailEvents.map(event=>({at:event.at,event})),...state.detailMessages.filter(message=>message.at>=oldest).map(message=>({at:message.at,message})),
    ...state.detailTranscript.filter(entry=>entry.at>=oldest).map(entry=>({at:entry.at,said:entry})),
    ...state.detailMedia.filter(item=>spoken && item.at>=oldest).map(item=>({at:item.at,media:item}))].sort((a,b)=>a.at-b.at);
  if (!items.length) log.append(node('p','chat-empty','No retained activity for this session yet.'));
  let day='', sender='', line='';
  for (const item of items) {
    if (date(item.at)!==day) {day=date(item.at);sender='';line='';log.append(node('div','chat-day',day));}
    if (item.event && spoken && !$('raw-events').checked) {
      // Status lines belong between the messages, but a line repeated, or one that only says the session
      // is still running, is the noise that buries the exchange. The first of a pair carries the dot colour.
      const said=statusWords(item.event);
      if (said) { if (said===line) continue; line=said; }
      else if (item.event.kind==='heartbeat') continue;
      log.append(chatStatus(item.event));continue;
    }
    const who=item.message || item.said?.role==='user' ? 'you' : 'agent';
    log.append(item.message ? chatMessage(item.message,sender!==who) : item.said ? chatSaid(item.said,row,sender!==who) : item.media ? chatMedia(item.media,row,sender!==who) : chatEvent(item.event,row,sender!==who));sender=who;
  }
  return log;
}
function detailOverview(row, digest) {
  const identity=$('detail-identity');
  identity.className=agentClass(row);
  identity.replaceChildren(agentMark(row),node('strong','agent-label',agentName(row)),
    node('span','detail-host','on '+hostName(row)),status(row.effective_state));
  const box=node('header','detail-overview'), meta=node('div','detail-context');
  if (row.project || row.topic) meta.append(node('strong','',row.project || row.topic));
  if (row.updated_at) meta.append(ago(row.updated_at,'detail-age'));
  const title=node('h2','',workTitle(row));title.id='detail-title';
  box.append(meta,title);

  // Keep the actual request separate from generated prose, even while a digest is pending.
  const request=row.needs_you ? row.step || row.blocker || 'Waiting for a reply.' : row.blocker;
  const latest=row.outcome || (!request && row.step);
  const text=digest?.sentences.join(' ') || latest;
  if (text && text!==title.textContent && text!==request) {
    const summary=detailSection(digest ? 'Summary' : row.outcome ? 'Outcome' : 'Latest update',text);
    summary.classList.add('session-summary');
    if (digest) summary.title='Summarized from reported activity, excluding conversation text.';
    box.append(summary);
  }
  if (request && request!==title.textContent) {
    const callout=detailSection(row.needs_you ? 'Needs your input' : 'Blocked',request);
    callout.classList.add('detail-request',row.needs_you ? 'question' : 'blocked');
    box.append(callout);
  }
  const hint=box.querySelector('.detail-request') || box;
  if (row.watched && !takesInput(row) && ACTIVE.concat('lost_contact').includes(row.effective_state))
    hint.append(node('p','reply-hint','Reply in '+agentName(row)+' on '+hostName(row)+'.'));
  if (listeningLeft(row)) hint.append(node('p','reply-hint','Listening for input · '+duration(listeningLeft(row))+' left'));
  const changes=changesLine(row.changes,false);
  if (changes) box.append(changes);
  return box;
}
function visualSection(row) {
  const shots=state.detailTranscript.length ? [] : state.detailMedia, links=row.evidence||[];
  const box=node('section','detail-section attachments');
  if (shots.length) {
    box.append(node('h3','',count(shots.length,'picture','pictures')));
    const grid=node('div','visual-grid');shots.forEach(item=>grid.append(visualTile(item)));box.append(grid);
  }
  if (links.length) box.append(node('h3','','Evidence'),evidence(links));
  return box;
}
function visualTile(item) {
  const figure=node('figure','visual-tile');figure.append(mediaLink(item,'visual-open'));
  const caption=node('figcaption','visual-caption');
  caption.append(node('span','',mediaLabel(item)),ago(item.at,'visual-time'));
  figure.append(caption);return figure;
}
// The running commentary itself, which is what the sentences above are written out of. Kept, but quiet:
// a line that repeats the one before it, or the title, says nothing new.
function lineSection(row, open) {
  const title=workTitle(row); let last='';
  const list=node('ol','line-list'), shown=[];
  for (const event of state.detailEvents) {
    const text=statusWords(event);
    if (!text || text===last || text===title) continue;
    last=text;
    const li=node('li');li.append(node('span','',text),ago(event.at,'line-time'));shown.push(li);
  }
  shown.forEach(li=>list.append(li));
  const box=fold('detail-lines-'+key(row),'Activity'+(shown.length?' · '+shown.length:''),'detail-fold',open);
  if (!shown.length && !state.detailMore) return null;
  box.append(list);
  if (state.detailMore) {
    const older=node('button','load-more','Load earlier activity');
    older.addEventListener('click',()=>loadDetail(true));box.append(older);
  }
  return box;
}
function renderDetail(row) {
  const content=$('detail-content'), top=content.scrollTop, fromBottom=content.scrollHeight-top-content.clientHeight;
  const focused=content.contains(document.activeElement) && document.activeElement.id;
  content.replaceChildren();
  const digest=sessionDigest(row);
  content.append(detailOverview(row,digest));
  if (row.evidence?.length || (state.detailMedia.length && !state.detailTranscript.length)) content.append(visualSection(row));
  const info=fold('detail-info-'+key(row),'Session details','detail-fold');
  const facts=node('dl','detail-facts');
  for (const [label,value] of [['Host',row.machine],['Project',row.project],['Agent',row.agent],['Source',row.source],['Session',row.session],['Branch',row.branch],['Tokens',sessionTokens(row.tokens)?.long],['Changes',changesShown(row.changes) ? changesText(row.changes,true) : null],['Updated',row.updated_at ? new Date(row.updated_at*1000).toLocaleString() : null]]) {
    if (value instanceof Node) { const dd=node('dd');dd.append(value);if(label==='Changes' && row.changes.shared)dd.append(' (shared folder)');facts.append(node('dt','',label),dd); }
    else if (value) facts.append(node('dt','',label),node('dd','',value));
  }
  info.querySelector('summary').id='detail-info-toggle';
  info.append(facts);
  if (row.needs_you && row.blocker && row.step && row.blocker!==row.step) info.append(detailSection('Blocker',row.blocker));
  if (row.outcome && digest && !digest.sentences.includes(row.outcome)) info.append(detailSection('Reported outcome',row.outcome));
  if (row.previous_outcome) info.append(detailSection('Previous outcome (superseded)',row.previous_outcome));
  if (takesInput(row)) {
    const label=node('label','wake-setting'), choice=node('input');choice.type='checkbox';choice.id='detail-wake';choice.checked=!!row.wake;
    label.append(choice,document.createTextNode(' Allow dashboard messages to wake this session'));
    const help=node('p','project-meta',hostResumes(row) ? hostName(row)+' resumes this session for a message even after it has ended.'
      : 'Requires host wake support. Messages stay queued until a delivery path accepts them.');
    choice.addEventListener('change',async()=>{
      const enabled=choice.checked;
      if(!storedToken()){choice.checked=!enabled;help.textContent='Add the input token in the message panel to change wake permission.';return;}
      choice.disabled=true;
      try {
        const response=await setWake(row,enabled);
        if(!response.ok)throw Error('Could not change wake permission ('+response.status+').');
        await loadDetail(false);
      } catch(error){choice.checked=!enabled;help.textContent=error.message;}
      finally{choice.disabled=false;}
    });
    info.append(label,help);
  }
  if (row.parent && row.parent.includes('/')) {
    const index=row.parent.indexOf('/'), parent=node('button','text-button','Open parent session ↗');
    parent.addEventListener('click',()=>openSession({source:row.parent.slice(0,index),session:row.parent.slice(index+1)}));info.append(parent);
  }
  content.append(info);
  const rawLabel=node('label','check-label'),raw=node('input');raw.type='checkbox';raw.id='detail-raw';raw.checked=$('raw-events').checked;
  rawLabel.append(raw,document.createTextNode('Include lifecycle events in activity'));info.append(rawLabel);
  raw.addEventListener('change',()=>{$('raw-events').checked=raw.checked;state.detailEvents=[];state.detailRendered=null;loadDetail(false);});
  if (state.detailTranscript.length || state.detailMessages.length || raw.checked) {
    const heading=node('h3','log-heading',state.detailTranscript.length || state.detailMessages.length ? 'Conversation' : 'Activity');
    const latest=node('button','text-button','Jump to latest ↓');
    latest.id='detail-latest';
    latest.addEventListener('click',()=>{content.scrollTop=content.scrollHeight;content.focus({preventScroll:true});});
    heading.append(latest);
    content.append(heading,chatLog(row));
  } else {
    const lines=lineSection(row,!digest);
    if (lines) {lines.querySelector('summary').id='detail-lines-toggle';content.append(lines);}
  }
  if (focused) $(focused)?.focus({preventScroll:true});
  // Follow the conversation from the bottom, but leave a reader who scrolled up where they are.
  if (state.detailScroll==='top') content.scrollTop=0;
  else if (state.detailScroll==='older' && content.querySelector('.chat-log')) content.scrollTop=content.scrollHeight-content.clientHeight-fromBottom;
  else if (state.detailScroll==='bottom' || (top>0 && fromBottom<80 && content.querySelector('.chat-log'))) content.scrollTop=content.scrollHeight;
  else content.scrollTop=top;
}
function growComposer() { const text=$('message-text');text.style.height='auto';if (text.scrollHeight) text.style.height=text.scrollHeight+2+'px'; }
async function openSession(row) {
  state.detailScroll='top';
  state.selected={source:row.source,session:row.session};state.detailEvents=[];state.detailBefore=null;state.detailMore=false;state.detailRendered='';state.detailMessages=[];state.detailTranscript=[];state.detailMedia=[];
  $('message-text').value=restoredDraft && key(restoredDraft)===key(row) ? restoredDraft.text : '';restoredDraft=null;$('message-status').textContent='';$('session-input').hidden=true;
  $('detail-identity').textContent='Session';
  const known=sessionOf(row);
  if (known) { renderDetail(known);state.detailScroll='top'; }
  else { const loading=node('h2','','Loading session…');loading.id='detail-title';$('detail-content').replaceChildren(loading); }
  if (!$('session-dialog').open) $('session-dialog').showModal();
  growComposer();route();await loadDetail(false);
}
async function loadDetail(older) {
  const selected=state.selected;if (!selected) return;
  const request=++state.detailRequest;
  const params=new URLSearchParams({...selected,order:'desc',limit:'100'});
  if ($('raw-events').checked) params.set('exclude_kind','heartbeat');else params.set('meaningful','1');
  if (older && state.detailBefore) params.set('before',String(state.detailBefore));
  try {
    const [sessions,events,inbox,said,shown]=await Promise.all([api('/sessions',new URLSearchParams(selected)),api('/events',params),
      api(sessionPath(selected)+'/messages').catch(()=>null),api(sessionPath(selected)+'/transcript').catch(()=>null),
      api(sessionPath(selected)+'/media').catch(()=>null)]);
    if (request!==state.detailRequest || !state.selected || key(selected)!==key(state.selected)) return;
    if (!older && state.detailEvents.length>100) return; // keep an explicitly paged history stable
    state.detailEvents=older ? state.detailEvents.concat(events.events) : events.events;
    state.detailBefore=events.next_before;state.detailMore=events.events.length===100;state.detailMessages=inbox?.messages || [];state.detailTranscript=said?.messages || [];state.detailMedia=shown?.media || [];
    if (older) state.detailScroll='older';
    const row=sessions.sessions[0] || {...selected,goal:'Session not in current projection',effective_state:'lost_contact'};
    const snapshot=JSON.stringify({row,digest:sessionDigest(row),events:state.detailEvents,messages:state.detailMessages,said:state.detailTranscript,media:state.detailMedia,raw:$('raw-events').checked});
    renderInput(row,inbox);growComposer(); // first, so the composer's height is settled before the log scrolls
    if (snapshot!==state.detailRendered) { state.detailRendered=snapshot;renderDetail(row); }
    state.detailScroll='';
  } catch (error) {
    if (request!==state.detailRequest) return;
    const title=node('h2','','Could not load this session');title.id='detail-title';
    $('detail-content').replaceChildren(title,node('p','detail-error',error.message));
    state.detailRendered=null;
  }
}
function sessionPath(row) { return '/sessions/'+encodeURIComponent(row.source)+'/'+encodeURIComponent(row.session); }
function renderInput(row, inbox) {
  const box=$('session-input');
  box.hidden=!takesInput(row) || !inbox;
  if (box.hidden) return;
  $('input-note').textContent=inputNote(row,inbox.input);
  const token=!!storedToken();
  $('message-form').hidden=!inbox.input || !token;$('token-form').hidden=!inbox.input || token;
}
async function sendMessage(event) {
  event.preventDefault();
  const selected=state.selected, text=$('message-text').value.trim();
  if (!selected || !text) return;
  $('message-send').disabled=true;$('message-status').textContent='Sending…';
  const row=state.sessions.find(item=>key(item)===key(selected)) || selected, result=await postMessage(row,text);
  $('message-status').textContent=result.message;$('message-send').disabled=false;
  if (result.ok) {$('message-text').value='';growComposer();}
  state.detailScroll='bottom';await loadDetail(false);
}
$('message-form').addEventListener('submit',sendMessage);
$('message-text').addEventListener('input',growComposer);
$('message-text').addEventListener('keydown',event=>{if(event.key==='Enter' && !event.shiftKey && !event.isComposing) sendMessage(event);});
$('token-form').addEventListener('submit',event=>{event.preventDefault();const value=$('token-input').value.trim();if(!value) return;storeToken(value);$('token-input').value='';$('message-status').textContent='';loadDetail(false);});
// Answer the click from what is already loaded; the refresh then brings it up to date.
function filtersChanged() {
  state.events=[];state.before=null;state.more=false;state.eventsLoading=true;route();
  if (state.synced) render();
  refresh();
}
$('reset-filters').addEventListener('click',()=>{
  for (const id of ['host','agent','project','search']) $(id).value='';
  state.filter='';state.todayFocus='';state.drilled=false;$('nav-search').open=false;
  filtersChanged();
});
$('filters').addEventListener('submit',event=>event.preventDefault());
$('nav-search').addEventListener('toggle',()=>{if($('nav-search').open) $('search').focus();});
$('nav-search').addEventListener('keydown',event=>{if(event.key==='Escape') {event.preventDefault();$('nav-search').open=false;$('nav-search').querySelector('summary').focus();}});
$('search').addEventListener('input',()=>{clearTimeout(timer);timer=setTimeout(filtersChanged,250);});
for (const id of ['host','project','agent','period','heartbeats']) $(id).addEventListener('change',filtersChanged);
$('period').addEventListener('change',loadHistory);
document.querySelectorAll('button[data-view]').forEach(button=>button.addEventListener('click',()=>{
  state.view=button.dataset.view;state.filter='';state.todayFocus='';
  // Filters set by opening something from Today end with the way back; ones picked by hand stay.
  if (state.view==='today' && state.drilled) {
    for (const [id,value] of Object.entries(state.drilled)) $(id).value=value;
    loadHistory();
  }
  if (state.view==='today') state.drilled=false;
  filtersChanged();
}));
document.querySelectorAll('[data-state]').forEach(button=>button.addEventListener('click',()=>{state.view='now';state.filter=state.filter===button.dataset.state?'':button.dataset.state;route();render();}));
$('clear-state').addEventListener('click',()=>{state.filter='';route();render();});
$('resume-live').addEventListener('click',()=>{state.events=[];refresh();});
$('load-more').addEventListener('click',loadMore);
$('close-detail').addEventListener('click',()=>$('session-dialog').close());
$('session-dialog').addEventListener('close',event=>{
  if (event.currentTarget.open) return; // A new session opened before the queued close event ran.
  state.selected=null;++state.detailRequest;route();
});
$('session-dialog').addEventListener('click',event=>{if(event.target===$('session-dialog') && event.clientX<$('session-dialog').getBoundingClientRect().left) $('session-dialog').close();});
function readRoute() {
  const params=new URLSearchParams(location.hash.slice(1));
  // One-tap setup: any #...&token=... link stores the token and vanishes from the URL (fragments
  // never reach the server, so it leaves no trail) — no typing required on phones.
  if (params.get('token')) { storeToken(params.get('token')); history.replaceState(null,'',location.pathname); }
  state.view=['now','timeline','projects','media'].includes(params.get('view'))?params.get('view'):'today';state.filter=ACTIVE.includes(params.get('state'))?params.get('state'):'';
  state.todayFocus=TODAY_GROUPS.some(([id])=>id===params.get('focus')) ? params.get('focus') : '';
  $('search').value=params.get('search')||'';
  const horizon=params.get('period')||'3600';
  $('period').value=[...$('period').options].some(option=>option.value===horizon)?horizon:'3600';
  for (const id of ['host','project','agent']) {
    const value=params.get(id)||'';
    if (value && ![...$(id).options].some(option=>option.value===value)) $(id).append(new Option(value,value));
    $(id).value=value;
  }
  $('heartbeats').checked=params.get('heartbeats')==='1';
  $('raw-events').checked=params.get('details')==='1';
  if (params.get('source') && params.get('session')) openSession({source:params.get('source'),session:params.get('session')});
  else if ($('session-dialog').open) $('session-dialog').close();
  state.events=[];refresh();
}
window.addEventListener('hashchange',readRoute);
const historyPaused=()=>state.view==='timeline' && state.events.length>PAGE;
// The journal pushes a signal whenever anything changes; bursts of hook events collapse into one refetch.
let streamTimer;
function connectStream() {
  if (!window.EventSource) return;
  const stream=new EventSource('/stream');
  stream.onopen=()=>{state.live=true;checkVersion();};
  stream.onerror=()=>{state.live=false;};
  stream.onmessage=()=>{
    clearTimeout(streamTimer);
    streamTimer=setTimeout(backgroundRefresh,150);
  };
}
document.addEventListener('visibilitychange',()=>{if (!document.hidden) {checkVersion();if (!historyPaused()) refresh();}});
setInterval(()=>{
  renderResources(state.resources);
  if (!state.versionChecked || Date.now()-state.versionChecked>=60000) checkVersion();
  if (!document.hidden && state.historyAt && Date.now()-state.historyAt>=60000) loadHistory();
  document.querySelectorAll('time[data-at]').forEach(el=>{el.textContent=relative(el.dataset.at);});
  if (document.hidden || historyPaused() || state.refreshing) return;
  // Poll while the stream is down; when live, a slow refresh still catches lease expiry, which no event announces.
  if (!state.live || Date.now()-state.synced>=60000) refresh();
},5000);
renderResources();
connectStream();
readRoute();

$('raw-events').addEventListener('change',()=>{state.events=[];state.before=null;state.detailEvents=[];state.detailRendered=null;refresh();});
