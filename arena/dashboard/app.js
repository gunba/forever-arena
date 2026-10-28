import {resourceCharts, renderResourceDetails} from '/resources.js';
import {ArenaScenes} from '/scene.js';
const $ = id => document.getElementById(id);
const colors = ['#d8be73','#79c6dd','#97d683','#dca4da','#ed9875','#b1a4f7'];
const ns = 'http://www.w3.org/2000/svg';
const at = (object,path) => String(path).split('.').reduce((v,k)=>v?.[k],object);
const fmt = (v,d=2) => Number.isFinite(v) ? v.toLocaleString(undefined,{maximumFractionDigits:d}) : '—';
const compact = v => !Number.isFinite(v) ? '—' : Math.abs(v)>=1e6 ? `${fmt(v/1e6)}M` : Math.abs(v)>=1e3 ? `${fmt(v/1e3,1)}k` : fmt(v,4);
const duration = v => !Number.isFinite(v) ? '—' : v<60 ? `${fmt(v,0)}s` : `${fmt(v/60,1)}m`;
const humanize = v => String(v).replaceAll('_',' ');
let pinned = new URLSearchParams(location.search).get('run') || '';
let state = {}, rows = [], busy = false, pauseBusy = false, selectionRevision = 0, navSignature = '', dataSignature = '';
const expandedDiffs=new Set(),diffCache=new Map(),expandedSuiteBuilds=new Set(),expandedSuiteAgents=new Set(),expandedSuiteRecent=new Set();
let promptAnalysisOpen=false,ledgerOpen=false;
// Clicking an agent in a scene opens its details below the scene.
const scenes=new ArenaScenes((run,agent)=>{
  const key=`${run}/${agent}`;expandedSuiteAgents.add(key);
  const node=document.querySelector(`details.suite-agent[data-key="${CSS.escape(key)}"]`);
  if(node){node.open=true;node.scrollIntoView({behavior:'smooth',block:'nearest'});}
});

function el(tag,text,cls) {
  const node=document.createElement(tag);
  if(text!==undefined)node.textContent=text;
  if(cls)node.className=cls;
  return node;
}
function svgEl(tag,attrs,text) {
  const node=document.createElementNS(ns,tag);
  for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
  if(text!==undefined)node.textContent=text;
  return node;
}
function filterRows(spec) {
  return rows.filter(r=>(!spec.kind || (Array.isArray(spec.kind)?spec.kind.includes(r.kind):r.kind===spec.kind)) && Object.entries(spec.filters||{}).every(([k,v])=>(Array.isArray(v)?v:[v]).includes(at(r,k))));
}
function makeChart(spec) {
  const panel=el('article',undefined,'panel'),heading=el('div',undefined,'panel-heading');
  panel.dataset.chart=spec.title;
  heading.append(el('h2',spec.title||humanize(spec.y)),el('span',spec.y_unit||'','unit'));panel.append(heading);
  const groups=new Map();
  for(const row of spec.records || filterRows(spec)) {
    const x=at(row,spec.x),raw=at(row,spec.y);
    if(!Number.isFinite(x)||!Number.isFinite(raw))continue;
    const y=raw*(spec.factor??1),name=String(spec.group?at(row,spec.group)??'Unknown':spec.series_name||'Latest');
    if(!Number.isFinite(y))continue;
    if(!groups.has(name))groups.set(name,[]);
    const error=spec.error ? at(row,spec.error)*(spec.factor??1) : null;
    groups.get(name).push({x,y,error:Number.isFinite(error)&&error>=0?error:0});
  }
  if(!groups.size){panel.append(el('div',spec.empty||'No recorded samples','empty'));return panel;}
  const points=[...groups.values()].flat(),timeAxis=spec.x?.endsWith('_seconds');
  let minX=Infinity,maxX=-Infinity,minY=0,maxY=Number.isFinite(spec.y_max)?spec.y_max:0;
  for(const p of points){minX=Math.min(minX,p.x);maxX=Math.max(maxX,p.x);minY=Math.min(minY,p.y-p.error);maxY=Math.max(maxY,p.y+p.error);}
  if(minX===maxX){minX=Math.min(0,minX);maxX=maxX||1;}
  if(minY===maxY)maxY=minY+1;
  if(!Number.isFinite(spec.y_max))maxY+=(maxY-minY)*.06;
  const x=v=>48+(v-minX)/(maxX-minX)*298,y=v=>119-(v-minY)/(maxY-minY)*105;
  const svg=svgEl('svg',{viewBox:'0 0 360 143',class:'plot',role:'img','aria-label':`${spec.title}, ${spec.y_unit||'value'} versus ${humanize(spec.x)}`});
  const axis=v=>Math.abs(v)>0&&Math.abs(v)<.001?v.toExponential(1):Math.abs(v)>=1e3?compact(v):v.toLocaleString(undefined,{maximumSignificantDigits:3});
  for(let i=0;i<4;i++){
    const v=minY+(maxY-minY)*i/3;
    svg.append(svgEl('line',{x1:48,x2:346,y1:y(v),y2:y(v),class:'gridline'}),svgEl('text',{x:43,y:y(v)+3,'text-anchor':'end'},axis(v)));
  }
  for(let i=0;i<4;i++){
    const v=minX+(maxX-minX)*i/3;
    svg.append(svgEl('text',{x:x(v),y:136,'text-anchor':i===0?'start':i===3?'end':'middle'},timeAxis?duration(v):compact(v)));
  }
  const legend=el('div',undefined,'legend');let colorIndex=0;
  for(const [name,values] of groups){
    values.sort((a,b)=>a.x-b.x);
    const color=colors[colorIndex++%colors.length],last=values.at(-1);
    if(values.length>1)svg.append(svgEl('polyline',{points:values.map(p=>`${x(p.x)},${y(p.y)}`).join(' '),stroke:color,class:'series'}));
    for(const p of values)if(p.error)svg.append(svgEl('line',{x1:x(p.x),x2:x(p.x),y1:y(p.y-p.error),y2:y(p.y+p.error),stroke:color,opacity:.4}));
    svg.append(svgEl('circle',{cx:x(last.x),cy:y(last.y),r:2,fill:color}));
    const value=Math.abs(last.y)>0&&Math.abs(last.y)<.001?last.y.toExponential(2):Math.abs(last.y)>=1e3?compact(last.y):fmt(last.y,3);
    const label=el('span',`${name}: ${value}`);label.style.color=color;legend.append(label);
  }
  panel.append(svg,legend);
  if(spec.caption)panel.append(el('div',spec.caption,'chart-note'));
  return panel;
}
function chartSpecs() {
  const hardware=resourceCharts(state.resources);
  return [...(state.display?.charts||[]),...hardware];
}
function table(target,headings,data,columns=[],source=[]) {
  const grid=el('table'),head=el('thead'),tr=el('tr'),body=el('tbody');
  headings.forEach(h=>tr.append(el('th',h)));head.append(tr);
  for(const [index,record] of data.entries()){
    const row=el('tr');
    record.forEach((v,col)=>{
      const item=source[index];
      if(columns[col]?.key==='state'&&v==='Starting'&&item?.search&&Array.isArray(state.agent_assignments)){
        const assigned=state.agent_assignments.some(a=>a.workspace===item.search&&a.status==='fulfilled');
        v=assigned?'Launched · preparing':'Queued · waiting for an agent slot';
      }
      const value=v==null?'—':typeof v==='object'?JSON.stringify(v):String(v),cell=el('td');
      const event=columns[col]?.key==='changes'&&item
        ?rows.findLast(r=>r.kind==='candidate_result'&&r.agent===item.search&&r.candidate_id?.startsWith(item.candidate)):null;
      const identity=item?.candidate_id||event?.candidate_id;
      if(columns[col]?.link_run&&v){
        const link=el('a','Open');link.href=`/?run=${encodeURIComponent(String(v))}`;cell.append(link);
      }else if(columns[col]?.key==='changes'&&identity&&value!=='No changes'){
        const run=state.selected,key=`${run}/${item.search}/${identity}`,cacheKey=`${run}/${identity}`;
        const details=el('details'),body=el('pre','Loading complete changes…');details.open=expandedDiffs.has(key);
        async function load(){
          try{
            let changes=diffCache.get(cacheKey)||event?.changes;
            if(!changes){
              const response=await fetch(`/api/candidate-diff?run=${encodeURIComponent(run)}&id=${encodeURIComponent(identity)}`);
              if(!response.ok)throw new Error(`HTTP ${response.status}`);
              changes=await response.json();
            }
            diffCache.set(cacheKey,changes);body.textContent=JSON.stringify(changes,null,2);
          }catch(error){body.textContent=`Could not load changes: ${error.message}`;}
        }
        details.addEventListener('toggle',()=>{if(details.open){expandedDiffs.add(key);load();}else expandedDiffs.delete(key);});
        details.append(el('summary',value),body);cell.append(details);if(details.open)load();
      }else cell.textContent=value;
      row.append(cell);
    });body.append(row);
  }
  grid.append(head,body);target.replaceChildren(grid);
}
function flatNumbers(object,prefix='') {
  return Object.entries(object||{}).flatMap(([key,value])=>{
    const name=prefix?`${prefix}.${key}`:key;
    return Number.isFinite(value)?[[name,value]]:value&&typeof value==='object'&&!Array.isArray(value)?flatNumbers(value,name):[];
  });
}
function renderLedgers() {
  const latest=new Map();
  for(const row of rows)for(const [key,value]of flatNumbers(row))if(!['elapsed_seconds'].includes(key))latest.set(key,[value,row.elapsed_seconds]);
  table($('metrics-table'),['Metric','Recorded at','Value'],[...latest].map(([k,[v,t]])=>[k,duration(t),fmt(v,6)]));
  table($('events'),['Time','Event','Details'],rows.filter(r=>!['candidate_started'].includes(r.kind)).slice(-20).reverse().map(r=>[duration(r.elapsed_seconds),r.kind,
    Object.entries(r).filter(([k,v])=>!['kind','elapsed_seconds','recorded_at'].includes(k)&&v!==null).map(([k,v])=>`${k}=${typeof v==='object'?JSON.stringify(v):v}`).join(' · ')]));
  const definitions=[];
  for(const key of ['build','model','reasoning','parent_run','chain_round','created_at','prompt_mode'])if(state.manifest?.[key]!=null)definitions.push([humanize(key),String(state.manifest[key])]);
  $('models').replaceChildren(...definitions.map(([k,v])=>{const line=el('div',undefined,'definition');line.append(el('span',k),el('span',v));return line;}));
  $('downloads').replaceChildren(...(state.downloads||[]).map(name=>{const a=el('a',name);a.href=`/download/${encodeURIComponent(name)}?run=${encodeURIComponent(state.selected)}`;return a;}));
  const extras=$('extra-tables'),positions=new Map([...extras.querySelectorAll('[data-table-title]')].map(panel=>{
    const scroll=panel.querySelector('.table-scroll');return [panel.dataset.tableTitle,[scroll?.scrollTop||0,scroll?.scrollLeft||0]];
  }));extras.replaceChildren();
  for(const spec of state.display?.tables||[]){
    const panel=el('article',undefined,'panel'),body=el('div',undefined,'table-scroll'),columns=spec.columns||[];
    let entries=spec.rows||at(state,spec.source)||[];
    if(spec.title==='Additional agent prompts'&&Array.isArray(state.manifest?.prompt_variations)){
      entries=entries.map((row,index)=>({ ...row,prompt:[state.manifest.prompt_variations[index]||'(none)',
        ...(state.manifest.task_guidance?.[row.search]?[`Guidance: ${state.manifest.task_guidance[row.search]}`]:[]),
        ...(state.manifest.prompt_steering?.[row.search]||[]).map(text=>`Follow-up queued: ${text}`)].join('\n\n')}));
    }
    panel.dataset.tableTitle=spec.title||'Records';
    if(columns.some(c=>['prompt','changes','report','theory'].includes(c.key)||c.link_run)){panel.classList.add('wide');body.classList.add('text-wrap');}
    panel.append(el('h2',panel.dataset.tableTitle),body);
    table(body,columns.map(c=>c.label||c.key),entries.map(r=>columns.map(c=>at(r,c.key))),columns,entries);extras.append(panel);
    const previous=positions.get(panel.dataset.tableTitle);if(previous){body.scrollTop=previous[0];body.scrollLeft=previous[1];}
  }
  if(state.ledger){
    const panel=el('article',undefined,'panel wide'),details=el('details',undefined,'ledger');
    const lines=state.ledger.split('\n').filter(line=>/^\d+\./.test(line)).length;
    details.open=ledgerOpen;details.addEventListener('toggle',()=>{ledgerOpen=details.open;});
    details.append(el('summary',`${lines} numbered findings carried into every task in this lineage`),el('pre',state.ledger));
    panel.append(el('h2','Build ledger'),details);extras.append(panel);
  }
}
function suiteName(value){return humanize(value).replace(/\b\w/g,c=>c.toUpperCase());}
function suiteDiff(run,candidate){
  const details=el('details',undefined,'suite-diff'),body=el('pre','Loading complete changes…');
  const key=`${run}/${candidate.candidate_id}`,summary=el('summary',candidate.changes||'View changes');
  details.open=expandedDiffs.has(key);
  async function load(){
    try{
      let changes=diffCache.get(key);
      if(!changes){
        const response=await fetch(`/api/candidate-diff?run=${encodeURIComponent(run)}&id=${encodeURIComponent(candidate.candidate_id)}`);
        if(!response.ok)throw new Error(`HTTP ${response.status}`);
        changes=await response.json();diffCache.set(key,changes);
      }
      body.textContent=JSON.stringify(changes,null,2);
    }catch(error){body.textContent=`Could not load changes: ${error.message}`;}
  }
  details.addEventListener('toggle',()=>{if(details.open){expandedDiffs.add(key);load();}else expandedDiffs.delete(key);});
  details.append(summary,body);if(details.open)load();return details;
}
function suiteAgent(build,agent){
  const details=el('details',undefined,'suite-agent'),key=`${build.run}/${agent.search}`;
  details.dataset.key=key;details.open=expandedSuiteAgents.has(key);
  details.addEventListener('toggle',()=>{if(details.open)expandedSuiteAgents.add(key);else expandedSuiteAgents.delete(key);});
  const header=el('summary'),name=el('strong',agent.search),status=el('span',agent.state||'Queued','suite-agent-state');
  const amount=el('span',`${fmt(agent.evaluations,0)} scored`,'suite-agent-count');
  const result=el('span',`${agent.state==='Eliminated'?'☠ Eliminated · ':agent.state==='Failed'||agent.state==='Timed out'?'Not promoted · ':''}${fmt(agent.best_dps,2)} DPS · ${agent.gain>=0?'+':''}${fmt(agent.gain,2)}`,'suite-agent-result');
  header.append(name,status,amount,result);
  if(agent.theory?.text)header.append(el('span',`Theory: ${agent.theory.text}`,'suite-agent-theory'));
  details.append(header);
  const content=el('div',undefined,'suite-agent-detail');
  if(agent.theory?.text){
    const when=agent.theory.recorded_at?new Date(agent.theory.recorded_at).toLocaleTimeString():'';
    content.append(el('div',`Latest theory · ${when}${agent.theory.revisions>1?` · revision ${agent.theory.revisions}`:''}${Number.isFinite(agent.theory.scored)?` · after ${fmt(agent.theory.scored,0)} scored`:''}`,'suite-detail-label'),el('p',agent.theory.text));
  }
  content.append(el('div','Additional prompt','suite-detail-label'),el('p',agent.prompt||'No additional prompt'));
  if(agent.guidance)content.append(el('div','Guidance','suite-detail-label'),el('p',agent.guidance));
  if(agent.style)content.append(el('div',`Prompt style · ${suiteName(agent.style)}`,'suite-detail-label'));
  for(const prompt of agent.steering||[])content.append(el('div','Follow-up · leader whisper or orchestrator','suite-detail-label'),el('p',prompt));
  for(const note of agent.collaboration||[])content.append(el('div','Reported shared work','suite-detail-label'),el('p',note));
  if(agent.best_candidate){
    content.append(el('div','Best search-bank change','suite-detail-label'));
    if(agent.best_candidate.candidate_id)content.append(suiteDiff(build.run,agent.best_candidate));
    else content.append(el('p',agent.best_candidate.changes||'No changes'));
  }else content.append(el('p','No improved candidate recorded yet.','suite-muted'));
  details.append(content);return details;
}
function suiteBuild(build){
  const active=build.active,card=el(active?'article':'details',undefined,`suite-build ${active?'is-active':'is-inactive'}`);
  if(!active){card.open=expandedSuiteBuilds.has(build.build);card.addEventListener('toggle',()=>{if(card.open)expandedSuiteBuilds.add(build.build);else expandedSuiteBuilds.delete(build.build);});}
  const header=el(active?'div':'summary',undefined,'suite-build-header'),icon=el('img');
  const className=String(build.class||'').toLowerCase();icon.className='suite-class-icon';icon.alt=`${build.class||'Class'} icon`;
  icon.src=`/game/wowhead/icons/large/class_${encodeURIComponent(className)}.jpg`;icon.loading='lazy';
  const title=el('div',undefined,'suite-build-title');
  const total=build.cumulative;
  const totalScope=total?.earlier_incomparable?`since ${duration(total.duration_seconds)} start`:'total';
  const classLabel=Number.isFinite(total?.gain_dps)?`${build.class||''} · ${total.gain_dps>=0?'+':''}${fmt(total.gain_dps,2)} DPS ${totalScope}`:build.class||'';
  title.append(el('strong',suiteName(build.build)),el('span',classLabel));
  let label=build.state||'Queued';
  if(active)label=build.run_state==='Evaluating'?'Confirming':'Active';
  else if(build.group==='attention')label='Needs attention';
  else if(build.group==='completed')label=build.stop_reason==='no_confirmed_improvement'?'No gain':'Plateau';
  else if(['Working','Preparing','Continuing','Running separately','Round complete · tracked separately'].includes(label))label='Queued';
  const badge=el('span',label,`suite-badge ${active?'active':build.group==='completed'?'completed':build.group==='attention'?'attention':''}`);
  badge.title=build.stop_reason==='no_confirmed_improvement'?'Stopped after a round with no independently confirmed improvement':build.group==='completed'?'Practical plateau reached for this sweep':build.reason||build.state||label;
  header.append(icon,title,badge);card.append(header);
  const content=el('div',undefined,'suite-build-content'),stats=el('div',undefined,'suite-build-stats');
  if(active&&build.scene&&build.run)content.append(scenes.mount(build.run,{...build.scene,class:build.scene.class||build.class}));
  const add=(label,value)=>{const n=el('span',label);n.append(el('strong',value));stats.append(n);};
  add('First comparable baseline',Number.isFinite(total?.baseline_dps)?`${fmt(total.baseline_dps,2)} DPS`:'—');
  add('Total Δ',Number.isFinite(total?.gain_dps)?`${total.gain_dps>=0?'+':''}${fmt(total.gain_dps,2)} DPS${Number.isFinite(total.gain_pct)?` (${total.gain_pct>=0?'+':''}${fmt(total.gain_pct,2)}%)`:''}`:'—');
  add('Last round Δ',Number.isFinite(build.gain_dps)?`${build.gain_dps>=0?'+':''}${fmt(build.gain_dps,2)} DPS`:'—');
  add('Round',build.round||'—');
  content.append(stats);
  if(total){
    const explanation=total.method==='paired'
      ? `Total directly compares the original and current builds on ${fmt(total.fights,0)} shared ${duration(total.duration_seconds)} fights. The original build was re-simulated under the current encounter.`
      : `Total sums confirmed paired gains across ${total.winning_rounds} winning ${total.winning_rounds===1?'round':'rounds'}, measured on separate holdout seed banks, versus the first comparable encounter.${total.earlier_incomparable?' Earlier runs used a different encounter or engine and are excluded.':''}`;
    content.append(el('p',explanation,'suite-muted'));
  }
  if(build.agents?.length){
    const heading=el('div',undefined,'suite-subheading');heading.append(el('span','Agent searches'),el('span','Search-bank results · open for prompt and changes'));content.append(heading);
    const agents=el('div',undefined,'suite-agent-list');for(const agent of build.agents)agents.append(suiteAgent(build,agent));content.append(agents);
  }else content.append(el('p','No agent searches have started.','suite-muted'));
  for(const report of build.reports||[])content.append(el('p',`${report.search||'Agent'} · ${report.report}`,'suite-report'));
  if(build.recent?.length){
    const recent=el('details',undefined,'suite-recent'),key=build.run;recent.open=expandedSuiteRecent.has(key);
    recent.addEventListener('toggle',()=>{if(recent.open)expandedSuiteRecent.add(key);else expandedSuiteRecent.delete(key);});
    recent.append(el('summary',`Recent candidates (${build.recent.length})`));
    const list=el('div',undefined,'suite-recent-list');for(const candidate of build.recent){
      const line=el('div',undefined,'suite-recent-row');line.append(el('span',`${candidate.search} · ${fmt(candidate.dps,2)} DPS · ${candidate.gain>=0?'+':''}${fmt(candidate.gain,2)}`));
      if(candidate.candidate_id)line.append(suiteDiff(build.run,candidate));else line.append(el('span',candidate.changes||''));
      if(candidate.eligibility&&candidate.eligibility!=='Eligible')line.append(el('span',candidate.eligibility,'suite-report'));
      list.append(line);
    }recent.append(list);content.append(recent);
  }
  if(build.run){const link=el('a','Open complete run history','suite-run-link');link.href=`/?run=${encodeURIComponent(build.run)}`;content.append(link);}
  if(build.reason&&build.state==='Failed')content.append(el('p',build.reason,'suite-report'));
  card.append(content);return card;
}
function promptAnalysis(){
  const analysis=state.suite?.prompt_analysis;if(!analysis?.updated_records)return null;
  const details=el('details',undefined,'suite-prompt-analysis');details.open=promptAnalysisOpen;
  details.addEventListener('toggle',()=>{promptAnalysisOpen=details.open;});
  details.append(el('summary',`Prompt outcomes · ${analysis.updated_records} agent records`),el('p',analysis.note,'suite-muted'));
  if(state.suite?.prompt_tracking?.state==='error')details.append(el('p',`Prompt tracking needs attention: ${state.suite.prompt_tracking.message}`,'suite-report'));
  const download=el('a','Download per-agent prompt and result data');download.href=`/download/prompt-results.jsonl?run=${encodeURIComponent(state.selected)}`;details.append(download);
  if(analysis.style_ranking?.length){
    const panel=el('div',undefined,'suite-analysis-table');panel.append(el('h3','Style steering · new runs draw prompts by these ranks'));
    const body=el('div',undefined,'table-scroll');panel.append(body);
    table(body,['Style','Family','Outcomes','Rank used','Observed rank'],analysis.style_ranking.map(r=>[suiteName(r.style),suiteName(r.family),r.outcomes,fmt(r.rank_mean,3),r.raw_rank_mean==null?'—':fmt(r.raw_rank_mean,3)]));
    details.append(panel);
  }
  for(const [title,records,isTarget] of [['Approach',analysis.by_angle,false],['Prompt style',analysis.by_style,false],['Claimed benchmark target',analysis.by_claimed_target_pct,true]]){
    const panel=el('div',undefined,'suite-analysis-table');panel.append(el('h3',title));
    const body=el('div',undefined,'table-scroll');panel.append(body);
    table(body,[title,'Started','Finished','Checked','Improved','Round winners','Mean checked Δ','Review','Follow-ups','Shared work'],(records||[]).map(r=>[
      r.group==='unclassified'?'Earlier / unclassified':isTarget?`${fmt(Number(r.group),0)}%`:suiteName(r.group),
      r.started,r.finished,r.confirmed,r.confirmed_improvements,r.selected_winners,r.mean_holdout_gain_pct==null?'—':`${r.mean_holdout_gain_pct>=0?'+':''}${fmt(r.mean_holdout_gain_pct,2)}%`,r.flagged_for_review,r.with_strategy_followup,r.with_observed_collaboration??0]));
    details.append(panel);
  }
  details.append(el('p','Rank is the share of same-run agents an agent beat on independent fights (0.5 is average); “rank used” adds six average outcomes to every style so new styles get tried. “Improved” means the independently checked lower bound exceeded zero; “round winners” are the selected finalists. Review-flagged candidates are excluded. Shared work is recorded only when observed, so counts may be incomplete. Some earlier approach labels were inferred from prompt text.','suite-muted'));
  return details;
}
function suiteGroups(builds){
  const groups={active:[],attention:[],completed:[],waiting:[],not_selected:[]};
  for(const build of builds)(groups[build.group]||groups.waiting).push(build);
  return groups;
}
function renderSuite(){
  const target=$('suite-overview'),groups=suiteGroups(state.suite?.builds||[]),sections=[];
  scenes.prune(new Set(groups.active.map(build=>build.run)));
  const analysis=promptAnalysis();if(analysis)sections.push(analysis);
  $('suite-attention-link').hidden=!groups.attention.length;
  for(const [id,title,items,optional] of [
    ['active-builds','Currently active',groups.active,false],
    ['attention-builds','Needs attention',groups.attention,true],
    ['completed-builds','Completed',groups.completed,false],
    ['waiting-builds','Waiting / queued',groups.waiting,false],
    ['unselected-builds','Not selected',groups.not_selected,true]]){
    if(optional&&!items.length)continue;
    const section=el('section',undefined,'suite-section');section.id=id;
    const heading=el('div',undefined,'suite-section-heading');heading.append(el('h2',title),el('span',`${items.length} builds`));section.append(heading);
    const grid=el('div',undefined,id==='active-builds'?'suite-grid active-grid':'suite-grid inactive-grid');
    for(const build of items)grid.append(suiteBuild(build));
    if(!items.length)grid.append(el('p','None at the moment.','suite-muted'));section.append(grid);sections.push(section);
  }
  target.replaceChildren(...sections);
}
function renderNav() {
  const catalog=state.run_summaries||[],signature=JSON.stringify([catalog.map(r=>[r.id,r.title,r.state]),pinned]);
  if(signature===navSignature)return;
  navSignature=signature;
  const select=$('run-select'),auto=el('option','AUTO · active suite (latest run if idle)');auto.value='';
  select.replaceChildren(auto);
  for(const [bucket,label]of [['live','Live'],['finished','Finished'],['stopped','Stopped / failed'],['other','Other']]){
    const list=catalog.filter(r=>r.bucket===bucket);if(!list.length)continue;
    const group=el('optgroup');group.label=label;
    for(const run of list){const option=el('option',`${run.id} · ${run.state}`);option.value=run.id;group.append(option);}select.append(group);
  }
  if(pinned&&!catalog.some(r=>r.id===pinned)){const missing=el('option',`${pinned} · unavailable`);missing.value=pinned;select.append(missing);}
  select.value=pinned;
}
function renderPause(){
  const pause=state.pause,button=$('pause-control'),status=$('pause-status');
  const shown=Boolean(pause&&(pause.live||pause.requested));
  button.hidden=!shown;status.hidden=!shown||pause.state==='Running';
  if(!shown)return;
  const n=pause.rounds_running.length;
  status.textContent=pause.state==='Pausing'?`PAUSING · ${n} ${n===1?'round':'rounds'} finishing`:'PAUSED';
  button.textContent=pause.state==='Running'?'Pause after current round':'Resume';
  button.title=pause.state==='Running'
    ?'Rounds under way finish and save their results; no new build or round starts until you resume.'
    :'Start new builds and rounds again.';
  button.disabled=pauseBusy;
}
async function setPaused(){
  const pause=state.pause;if(!pause||pauseBusy)return;
  pauseBusy=true;renderPause();
  try{
    const response=await fetch('/api/pause',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({run:pause.run,paused:pause.state==='Running'})});
    if(!response.ok)throw new Error(await response.text()||`HTTP ${response.status}`);
    state.pause=await response.json();
  }catch(error){
    $('errors').hidden=false;$('errors').textContent=`Pause control failed: ${error.message}`;
  }finally{
    pauseBusy=false;renderPause();
  }
}
function render() {
  const suite=state.manifest?.format==='dps-agent-suite-v1',extras=$('extra-tables'),isSearch=(state.display?.tables||[]).some(t=>(t.columns||[]).some(c=>c.key==='prompt'));
  $('suite-overview').hidden=!suite;$('suite-nav').hidden=!suite;
  $('charts').hidden=suite;$('ledgers').hidden=suite;extras.hidden=suite;$('hardware-details').hidden=suite;
  const anchor=isSearch?$('charts'):document.querySelector('main footer');
  if(extras.nextElementSibling!==anchor)anchor.before(extras);
  renderNav();renderPause();
  const groups=suiteGroups(state.suite?.builds||[]);
  $('run-title').textContent=state.selected||'No runs found';
  const paused=state.pause&&state.pause.state!=='Running'&&state.pause.live?state.pause.state:null;
  const runState=paused||(suite&&groups.active.length&&state.status?.state==='Completed'?'Running · delegated searches':state.status?.state||'Unknown');
  $('run-status').textContent=`${pinned?'PINNED':'AUTO'} · ${runState}`;
  $('run-subtitle').textContent=[state.display?.title,state.display?.subtitle].filter(Boolean).join(' · ');
  const stopPolicy=state.suite?.stop_policy?.default;
  const stopNote=stopPolicy?`${stopPolicy.unconfirmed_rounds===0?'No no-gain round limit':`Stop after ${stopPolicy.unconfirmed_rounds} consecutive ${stopPolicy.unconfirmed_rounds===1?'round':'rounds'} with no independently confirmed improvement`}; per-build overrides are supported. A stop does not prove a global optimum.`:state.display?.note;
  const claimNote='Competitive prompt claims are unverified; only simulator scores are measurements.';
  $('run-note').textContent=[stopNote,(suite||state.manifest?.prompt_mode==='competitive_claims')&&!String(stopNote||'').includes(claimNote)?claimNote:''].filter(Boolean).join(' ');
  const scored=rows.filter(r=>r.kind==='candidate_result'),eligible=scored.filter(r=>r.promotion_eligible!==false);
  const bestGain=eligible.length?Math.max(...eligible.map(r=>r.paired_gain)):NaN;
  const counters=suite
    ?[['Active builds',fmt(groups.active.length,0)],['Completed',fmt(groups.completed.length,0)],['Waiting / queued',fmt(groups.waiting.length,0)],['Needs attention',fmt(groups.attention.length,0)],['Agents per build',fmt(state.manifest.agents_per_build,0)],['Search fights',fmt(state.manifest.fights,0)],['Confirmation fights',fmt(state.manifest.confirm_fights,0)]]
    :[['Run time',duration(rows.at(-1)?.elapsed_seconds)],['Agents',fmt(state.manifest?.agents?.length,0)],['Scored',fmt(scored.length,0)],['Best search Δ',Number.isFinite(bestGain)?`${bestGain>=0?'+':''}${fmt(bestGain,2)} DPS`:'—'],['Theories',fmt(Object.keys(state.theories||{}).length,0)],['Fights per score',fmt(state.manifest?.fights,0)]];
  $('counters').replaceChildren(...counters.map(([k,v])=>{const n=el('span',k);n.append(el('strong',v));return n;}));
  const specs=chartSpecs();
  const signature=JSON.stringify([state.selected,rows,state.display,state.suite,state.ledger,state.theories,state.scene,state.manifest?.prompt_variations,state.manifest?.task_guidance,state.manifest?.prompt_steering,state.agent_assignments,state.resources?.sampled_at,state.resources?.run?.pid]);
  if(signature!==dataSignature){
    dataSignature=signature;
    if(suite)renderSuite();
    const scene=$('arena-scene');scene.hidden=suite||!state.scene?.agents?.length;
    if(!scene.hidden)scene.replaceChildren(scenes.mount(state.selected,state.scene));
    else if(!suite)scenes.prune(new Set());
    $('charts').replaceChildren(...specs.map(makeChart));
    renderLedgers();
  }
  renderResourceDetails(state.resources,{el,fmt});
  $('errors').hidden=!state.errors?.length;$('errors').textContent=(state.errors||[]).join('\n');
  $('record-count').textContent=`${rows.length.toLocaleString()} records · ${specs.length} graphs`;
}
async function refresh() {
  if(busy)return;
  busy=true;const revision=selectionRevision;
  try{
    const response=await fetch(`/api/state${pinned?`?run=${encodeURIComponent(pinned)}`:''}`);
    if(!response.ok)throw new Error(`HTTP ${response.status}`);
    const next=await response.json();
    if(revision!==selectionRevision)return;
    state=next;
    rows=(state.metrics||[]).map(r=>({...r,kind:r.kind||'record',elapsed_seconds:r.elapsed_seconds??r.elapsed}));
    render();
    $('connection').textContent=`LIVE · ${new Date().toLocaleTimeString()}`;$('connection').className='';
  }catch(error){
    $('connection').textContent='DISCONNECTED · stale';$('connection').className='stale';
    $('errors').hidden=false;$('errors').textContent=`Refresh failed: ${error.message}. Displayed data may be stale.`;
    $('hardware-status').textContent='STALE · disconnected';$('hardware-status').className='stale';
  }finally{
    busy=false;if(revision!==selectionRevision)queueMicrotask(refresh);
  }
}
$('pause-control').addEventListener('click',setPaused);
$('run-select').addEventListener('change',event=>{
  pinned=event.target.value;selectionRevision++;
  const url=new URL(location.href);
  if(pinned)url.searchParams.set('run',pinned);else url.searchParams.delete('run');
  history.replaceState(null,'',url);refresh();
});
refresh();setInterval(refresh,3000);
