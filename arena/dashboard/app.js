// Forever Arena dashboard: one raid of agents on one build, the leader's orders, and the competition.
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const num = (v, d = 1) => Number.isFinite(v) ? v.toLocaleString(undefined, {minimumFractionDigits: d, maximumFractionDigits: d}) : '—';
const signed = (v, d = 1) => Number.isFinite(v) ? (v > 0 ? '+' : v < 0 ? '−' : '±') + num(Math.abs(v), d) : '—';
const short = a => String(a || '').replace(/^agent-/, 'a');
const CLASS = {Warrior: '#C69B6D', Paladin: '#F48CBA', Hunter: '#AAD372', Rogue: '#FFF468', Priest: '#FFFFFF', Shaman: '#0070DD',
  Mage: '#3FC7EB', Warlock: '#8788EE', Druid: '#FF7C0A'};
const FAMILY = {talents: '#b48ef0', rotation: '#4aa3ff', resources: '#5fd35f', proc_timing: '#ff9f40', whole_fight: '#e6cc80',
  theory: '#ff6b9d', gear: '#33d6c4', consumables: '#c6e04a', raid_buffs: '#f0a6d0', whole_kit: '#ffd100'};
const familyColour = f => FAMILY[f] || '#9a9a9a';
const PHASE = {preparing: 'Preparing', raid: 'Raid', sudden_death: 'Sudden death', confirming: 'Independent checks',
  winner_stage: "Winner's stage", done: 'Done'};

const DUMMY = `<svg viewBox="0 0 58 58"><rect width="58" height="58" fill="#2a2116"/>
<rect x="27" y="30" width="4" height="28" fill="#6b4a2b"/><rect x="14" y="34" width="30" height="4" fill="#6b4a2b"/>
<ellipse cx="29" cy="33" rx="11" ry="13" fill="#c9a86a"/><circle cx="29" cy="33" r="7" fill="#e8e0cc"/>
<circle cx="29" cy="33" r="5" fill="#b3261e"/><circle cx="29" cy="33" r="2.5" fill="#e8e0cc"/><circle cx="29" cy="33" r="1.2" fill="#b3261e"/>
<circle cx="29" cy="15" r="8" fill="#b89458"/><path d="M25 13l3 3M28 13l-3 3M30 13l3 3M33 13l-3 3" stroke="#3a2a18" stroke-width="1.2"/>
<path d="M24 19q5 3 10 0" stroke="#3a2a18" stroke-width="1" fill="none"/></svg>`;
const CROWN = `<svg viewBox="0 0 58 58"><rect width="58" height="58" fill="#1f1a2a"/>
<path d="M12 40l4-20 9 10 4-14 4 14 9-10 4 20z" fill="#ffd100" stroke="#8a6d00" stroke-width="1.5"/>
<rect x="12" y="40" width="34" height="6" fill="#e0b400" stroke="#8a6d00"/><circle cx="29" cy="34" r="3" fill="#c0262d"/>
<circle cx="19" cy="36" r="2" fill="#2d6bd0"/><circle cx="39" cy="36" r="2" fill="#2d6bd0"/></svg>`;

let runs = [], current = null, timer = null, openAgent = null, lastRun = null, drawerStamp = null;

async function get(path) {
  const response = await fetch(path, {cache: 'no-store'});
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return (response.headers.get('content-type') || '').includes('json') ? response.json() : response.text();
}

function pickDefault() {
  return (runs.find(r => r.live && r.kind === 'suite') || runs.find(r => r.live) || runs.find(r => !r.suite) || runs[0] || {}).id;
}

function renderPicker() {
  const picker = $('picker');
  picker.innerHTML = runs.map(r => `<option value="${esc(r.id)}"${r.id === current ? ' selected' : ''}>${r.live ? '● ' : ''}${esc(r.id)} · ${
    esc(r.kind === 'suite' ? 'suite' : PHASE[r.phase] || r.state)}</option>`).join('');
}

// A refresh can take longer than the polling interval on a large run; overlapping ones only pile up.
let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try { await refreshOnce(); } finally { refreshing = false; }
}

async function refreshOnce() {
  try {
    runs = (await get('/api/runs')).runs;
    if (location.hash === '#study') { renderPicker(); if (!$('study-sort')) await loadStudy(); return; }
    current = new URLSearchParams(location.search).get('run') || current || pickDefault();
    renderPicker();
    const meta = runs.find(r => r.id === current);
    if (!meta) { $('view').innerHTML = '<p class="dim">No runs yet.</p>'; return; }
    if (meta.kind === 'suite') renderSuite(await get(`/api/suite?id=${encodeURIComponent(current)}`));
    else renderRun(await get(`/api/run?id=${encodeURIComponent(current)}`));
    // The open drawer is fetched again only when its agent has a new parse or changes state.
    const seen = lastRun?.agents.find(x => x.id === openAgent);
    const stamp = seen && `${seen.scored}|${seen.state}|${seen.rejections}|${seen.activity?.calls}`;
    if (openAgent && stamp !== drawerStamp) { drawerStamp = stamp; await showAgent(openAgent, true); }
  } catch (error) {
    $('clock').textContent = `⚠ ${error.message}`;
    return;
  }
  $('clock').textContent = new Date().toLocaleTimeString();
}

// ---------------------------------------------------------------- run view
function banner(d) {
  const searching = d.agents.filter(a => a.state === 'Working' || a.state === 'Starting').length;
  if (d.phase === 'done' && d.result) {
    const w = d.result.winner;
    return w ? `<div class="title win">Victory · ${esc(short(w.agent))}</div><div class="sub">${signed(w.paired_gain, 2)} ± ${num(w.paired_standard_error, 2)} DPS on ${num(d.confirm_fights, 0)} independent fights</div>`
      : `<div class="title">No confirmed gain</div><div class="sub">The starting build stands</div>`;
  }
  if (d.phase === 'confirming') return `<div class="title">Independent checks</div><div class="sub">${num(d.confirm_fights, 0)} fresh fights per build</div>`;
  if (d.phase === 'winner_stage') return `<div class="title win">Winner's stage</div><div class="sub">${esc(short(d.agents.find(a => a.state === 'Working')?.id || ''))} improves on its winning build</div>`;
  if (d.phase === 'sudden_death') return `<div class="title sd">Sudden death</div><div class="sub">${d.finalists.map(a => esc(short(a))).join(' · ')}</div>`;
  if (d.leader && !d.tasks_ready) return `<div class="title">The raid assembles</div><div class="sub">The raid leader is writing ${d.agents.length} orders</div>`;
  return `<div class="title">Raid</div><div class="sub">${searching} of ${d.agents.length} searching · top ${d.finalist_count} go to sudden death</div>`;
}

function targetFrame(d) {
  const best = Math.max(0, ...d.agents.map(a => a.gain).filter(Number.isFinite));
  const colour = CLASS[d.class] || '#ccc';
  return `<div class="unitframe"><div class="portrait">${DUMMY}</div><div class="uf-body">
    <div class="uf-name"><span>Raid Target Dummy</span><span class="lvl">??</span></div>
    <div class="hp"><i style="transform:scaleX(1)"></i><span>Baseline ${num(d.baseline_dps)} DPS · best ${signed(best)}</span></div><div class="mp"></div>
    <div class="uf-sub"><b style="color:${colour}">${esc(d.build)}</b> · ${esc(d.race)} ${esc(d.class)} · round ${esc(d.round || 1)} ·
      ${num(d.duration, 0)} s · ${num(d.fights, 0)} fights/score${d.parent ? ` · <a href="?run=${encodeURIComponent(d.parent)}">previous round</a>` : ''}</div>
  </div></div>`;
}

function leaderFrame(d) {
  if (!d.leader) return `<div class="unitframe"><div class="portrait">${CROWN}</div><div class="uf-body"><div class="uf-name"><span>No raid leader</span></div>
    <div class="uf-sub">Prompts: ${esc(d.prompt_source || 'none')}</div></div></div>`;
  const l = d.leader, last = l.nudges.at(-1), report = l.reports.at(-1);
  const state = !l.assigned ? 'Not yet summoned' : !l.submitted ? 'Writing the orders…' : `${d.agents.length} orders · ${l.nudges.length} messages`;
  const line = report ? `“${esc(report.message.slice(0, 220))}”` : last ? `${last.to === 'raid' ? 'Raid warning' : '→ ' + esc(short(last.agent))}: “${esc(last.message.slice(0, 200))}”` : '';
  return `<div class="unitframe"><div class="portrait">${CROWN}</div><div class="uf-body">
    <div class="uf-name"><span>Raid Leader</span><span class="dim" style="font:11px system-ui">${esc(d.model || '')}</span></div>
    <div class="uf-sub">${state}</div><div class="uf-sub" style="color:var(--whisper)">${line}</div></div></div>`;
}

function stateIcon(a) {
  if (a.winner) return '<span class="icon" title="Winner">👑</span>';
  if (a.finalist && a.state === 'Working') return '<span class="icon working" title="Sudden death">⚔</span>';
  if (a.finalist) return '<span class="icon" title="Finalist">⚔</span>';
  return {Working: '<span class="icon working" title="Searching">●</span>', Starting: '<span class="icon dim" title="Waiting to start">◌</span>',
    Finished: '<span class="icon good" title="Finished">✓</span>', Eliminated: '', Failed: '<span class="icon bad" title="Failed">✗</span>'}[a.state] || '';
}

function ago(iso) {
  if (!iso) return '';
  const seconds = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return seconds < 60 ? `${Math.round(seconds)} s ago` : seconds < 3600 ? `${Math.round(seconds / 60)} min ago` : `${(seconds / 3600).toFixed(1)} h ago`;
}

// How far an agent's best build has moved from the theme: 2 at the edge, 1 leaning, 0 within.
const DRIFT = {edge: 2, leaning: 1, within: 0};
const drift = a => DRIFT[a.theme?.level] ?? 0;

// Agents prefix most commands with `cd <workspace> &&`; the card shows the rest.
const command = call => call.split('\n')[0].replace(/^\$ cd \S+ && /, '$ ');

const SORTS = {
  agent: (x, y) => x.id.localeCompare(y.id),
  place: (x, y) => (x.place ?? 1e9) - (y.place ?? 1e9) || x.id.localeCompare(y.id),
  theme: (x, y) => drift(y) - drift(x) || (y.theme?.moved ?? 0) - (x.theme?.moved ?? 0) || x.id.localeCompare(y.id),
  recent: (x, y) => String(y.activity?.last_at || y.last_scored_at || '').localeCompare(String(x.activity?.last_at || x.last_scored_at || '')),
};

function card(a, top) {
  const width = Number.isFinite(a.gain) && a.gain > 0 ? Math.min(100, 100 * a.gain / top) : 0;
  const cls = ['card', a.state === 'Eliminated' ? 'dead' : '', a.finalist ? 'final' : '', a.winner ? 'winner' : '',
    a.state === 'Failed' ? 'failed' : '', drift(a) === 2 ? 'edge' : ''].join(' ');
  const act = a.activity, last = a.last, rejection = a.last_rejection;
  const lastLine = rejection && (!a.last_scored_at || rejection.at > a.last_scored_at)
    ? `<span class="bad">rejected</span> ${esc(rejection.text)} <span class="dim">· ${ago(rejection.at)}</span>`
    : last ? `parsed ${num(last.dps)} (${signed(last.gain)})${last.eligible ? '' : ' <span class="bad">not promotable</span>'}${last.note ? ` · ${esc(last.note)}` : ''}${last.is_best ? ' <span class="good">· new best</span>' : last.changes.length ? ` <span class="dim">· ${esc(last.changes.join(' · '))}</span>` : ''} <span class="dim">· ${ago(a.last_scored_at)}</span>`
    : '';
  const doing = act && act.recent.length ? act.recent.map(r => `<div>${esc(command(r.call).slice(0, 220))}</div>`).join('') : '';
  const themeLine = a.theme ? `<div class="row theme ${a.theme.level}"><span class="lbl">Theme</span><div>${esc(a.theme.text)}</div></div>` : '';
  const strip = [a.style || 'no prompt', a.claim ? `+${a.claim}%` : '', a.nudges ? `✉ ${a.nudges}` : '', `${a.scored} parses`,
    a.rejections ? `${a.rejections} rejected` : '', act ? `${act.calls} commands` : ''].filter(Boolean).join(' · ');
  const finished = ['Finished', 'Eliminated', 'Failed'].includes(a.state) && act?.last_text;
  return `<div class="${cls}" data-agent="${esc(a.id)}">
    <div class="head"><i style="width:${width}%;background:${familyColour(a.family)}"></i>
      <span>${stateIcon(a)} ${esc(short(a.id))}${a.place ? ` <small>#${a.place}</small>` : ''}${drift(a) === 2 ? ' <span class="badge">theme edge</span>' : ''}</span>
      <b>${a.scored ? `${signed(a.gain)} <small>${num(a.best_dps)}</small>` : '—'}</b></div>
    <div class="row order" title="${esc(a.prompt)}"><span class="lbl">Order</span><div>${esc(a.prompt) || '<span class="dim">none</span>'}</div></div>
    <div class="row theory"><span class="lbl">Theory</span><div>${a.theory ? esc(a.theory) : '<span class="dim">none recorded</span>'}</div></div>
    ${themeLine}
    <div class="row"><span class="lbl">Best</span><div>${a.best_changes.length ? esc(a.best_changes.join(' · ')) : '<span class="dim">starting build</span>'}</div></div>
    ${lastLine ? `<div class="row"><span class="lbl">Last</span><div>${lastLine}</div></div>` : ''}
    ${finished ? `<div class="row says"><span class="lbl">Says</span><div>${esc(act.last_text)}</div></div>`
      : doing ? `<div class="row doing"><span class="lbl">Doing <small>${ago(act.last_at)}</small></span><div class="mono">${doing}</div></div>` : ''}

    ${a.check || a.final ? `<div class="row"><span class="lbl">Checks</span><div>${a.check ? `raid best ${signed(a.check.gain)} ± ${num(a.check.se)} on fresh fights` : ''}${a.final ? ` · final <span class="${a.final.confirmed ? 'good' : ''}">${signed(a.final.gain)} ± ${num(a.final.se)}</span>` : ''}</div></div>` : ''}
    <div class="style" style="background:${familyColour(a.family)}">${esc(strip)}</div></div>`;
}

function cards(d) {
  const top = Math.max(1e-9, ...d.agents.map(a => a.gain).filter(Number.isFinite));
  const order = localStorage.getItem('arena-sort') || 'agent';
  return [...d.agents].sort(SORTS[order] || SORTS.agent).map(a => card(a, top)).join('');
}

function meter(d) {
  const ranked = d.agents.filter(a => a.scored).sort((x, y) => (y.best_dps ?? 0) - (x.best_dps ?? 0));
  const rest = d.agents.filter(a => !a.scored);
  const top = Math.max(1e-9, ...ranked.map(a => a.gain).filter(Number.isFinite));
  const line = (a, i) => `<div class="line${a.state === 'Eliminated' ? ' out' : ''}" data-agent="${esc(a.id)}" title="${esc(a.prompt)}">
    <i style="width:${Math.max(0, Math.min(100, 100 * (a.gain || 0) / top))}%;background:${familyColour(a.family)}"></i>
    <span><b>${i + 1}. ${stateIcon(a)} ${esc(short(a.id))} <small class="style">${esc(a.style || '')}</small></b>
    <span>${signed(a.gain)} <small class="dim">(${num(a.best_dps)})</small></span></span></div>`;
  let html = '';
  ranked.forEach((a, i) => {
    html += line(a, i);
    if (i === d.finalist_count - 1 && ranked.length > d.finalist_count && (d.phase === 'raid' || d.phase === 'preparing'))
      html += '<div class="cut"><span>▲ sudden death · eliminated ▼</span></div>';
  });
  if (rest.length) html += `<div class="dim" style="margin-top:4px">No score yet: ${rest.map(a => esc(short(a.id))).join(', ')}</div>`;
  return html || '<p class="dim">No scores yet.</p>';
}

function logLines(d) {
  const best = {}, out = [];
  const time = r => r.at ? `<span class="t">${new Date(r.at).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}</span>` : '';
  for (const r of d.log) {
    const who = esc(short(r.agent));
    let line = '';
    switch (r.kind) {
      case 'baseline_complete': line = `<p class="sys">${time(r)}Baseline parse: ${num(r.dps)} DPS.</p>`; break;
      case 'candidate_result': {
        const record = r.eligible && r.gain > (best[r.agent] ?? 0);
        if (record) best[r.agent] = r.gain;
        line = record ? `<p class="best">${time(r)}${who} parsed ${num(r.dps)} DPS (${signed(r.gain)}) · new best${r.note ? ` <span class="dim">· ${esc(r.note)}</span>` : ''}</p>`
          : `<p class="miss">${time(r)}${who} parsed ${num(r.dps)} DPS (${signed(r.gain)})${r.eligible ? '' : ' · not promotable'}${r.note ? ` <span class="dim">· ${esc(r.note)}</span>` : ''}</p>`;
        break;
      }
      case 'candidate_failed': if (r.agent && r.agent !== 'coordinator') line = `<p class="rej">${time(r)}${who}'s build was rejected: ${esc(r.text)}</p>`; break;
      case 'agent_theory': line = `<p class="say">${time(r)}[${who}] says: ${esc(r.text)}</p>`; break;
      case 'agent_plateau': line = `<p class="sys">${time(r)}${who} finishes at a plateau: ${esc(r.text)}</p>`; break;
      case 'search_status': if (r.text === 'Finished') line = `<p class="sys">${time(r)}${who} has finished.</p>`; break;
      case 'leader_nudge': line = r.agent === 'raid' ? `<p class="rw">${time(r)}[Raid Warning] ${esc(r.text)}</p>`
        : `<p class="wh">${time(r)}[Raid Leader] whispers to ${who}: ${esc(r.text)}${r.style ? ` <span class="dim">(${esc(r.style)})</span>` : ''}</p>`; break;
      case 'leader_report': line = `<p class="rw">${time(r)}[Raid Leader]: ${esc(r.text)}</p>`; break;
      case 'sudden_death': line = `<p class="rw">${time(r)}SUDDEN DEATH: ${esc((r.finalists || []).map(short).join(', '))}. ${(r.eliminated || []).length} eliminated.</p>`; break;
      case 'confirmation_result': line = `<p class="sys">${time(r)}Independent check · ${who}: ${signed(r.gain, 2)} ± ${num(r.se, 2)} — ${r.confirmed ? 'CONFIRMED' : 'not confirmed'}</p>`; break;
      case 'winner_stage': line = `<p class="rw">${time(r)}WINNER'S STAGE: ${who} reads the other finalists' searches and improves on its build.</p>`; break;
      case 'winner_stage_result': line = `<p class="sys">${time(r)}Winner's stage · ${who}: ${r.text}</p>`; break;
      case 'agent_report': line = `<p class="sys">${time(r)}${who} reports a simulator issue: ${esc(r.text)}</p>`; break;
    }
    if (line) out.push(line);
  }
  return out.join('');
}

function renderRun(d) {
  lastRun = d;
  const scrolled = $('log') && $('log').scrollTop + $('log').clientHeight < $('log').scrollHeight - 20;
  const keepLog = scrolled ? $('log').scrollTop : null;
  const ledgerOpen = $('ledger')?.open;
  const sort = localStorage.getItem('arena-sort') || 'agent';
  const edge = d.agents.filter(a => drift(a) === 2).length;
  $('view').innerHTML = `
    <section class="top">
      <div class="panel">${targetFrame(d)}</div>
      <div class="panel banner">${banner(d)}</div>
      <div class="panel">${leaderFrame(d)}</div>
    </section>
    <section class="mid">
      <div class="panel"><h2>Raid <small>${d.agents.length} agents${edge ? ` · <span class="warn">${edge} at the theme's edge</span>` : ''}
        · sort <select id="sort">${Object.keys(SORTS).map(k => `<option${k === sort ? ' selected' : ''}>${k}</option>`).join('')}</select></small></h2>
        <div class="cards">${cards(d)}</div></div>
      <div class="side">
        <div class="panel meter"><h2>Damage meter</h2>${meter(d)}</div>
        <div class="panel"><h2>Combat log</h2><div class="log" id="log">${logLines(d)}</div></div>
      </div>
    </section>
    <div class="panel"><div class="stats">
      <span>State <b>${esc(d.state)}</b></span><span>Phase <b>${esc(PHASE[d.phase] || d.phase)}</b></span>
      <span>Model <b>${esc(d.model)} · ${esc(d.reasoning)}</b></span><span>Engine <b>wowsims/forever ${esc(d.upstream)}</b></span>
      <span>Checks <b>${num(d.confirm_fights, 0)} fights</b></span>${d.bounds ? `<span>Bounds <b>${esc(d.bounds)}</b></span>` : ''}</div></div>
    ${d.has_ledger ? `<div class="panel"><details id="ledger"${ledgerOpen ? ' open' : ''}><summary>Build ledger</summary><pre id="ledger-text">Loading…</pre></details></div>` : ''}`;
  const log = $('log');
  log.scrollTop = keepLog ?? log.scrollHeight;
  $('sort').onchange = event => { localStorage.setItem('arena-sort', event.target.value); renderRun(lastRun); };
  const ledger = $('ledger');
  if (ledger) {
    const load = () => get(`/api/ledger?id=${encodeURIComponent(d.id)}`).then(text => { $('ledger-text').textContent = text; });
    if (ledger.open) load();
    ledger.addEventListener('toggle', () => ledger.open && load());
  }
}

// ---------------------------------------------------------------- agent drawer
function themeTable(t) {
  return `<table><thead><tr><th>Tree</th><th class="num">Anchor</th><th class="num">Start</th><th class="num">Best</th><th class="num">Bound</th></tr></thead><tbody>
    ${t.trees.map(r => `<tr><td>${esc(r.tree)}${r.identity ? ' <small class="dim">(theme)</small>' : ''}</td><td class="num">${r.anchor}</td><td class="num">${r.start}</td>
      <td class="num ${r.at_limit ? 'warn' : ''}">${r.now}</td><td class="num">${r.limit == null ? '' : (r.identity ? '≥ ' : '≤ ') + r.limit}</td></tr>`).join('')}</tbody></table>
    ${t.weapons ? `<p class="warn">Weapons: ${esc(t.weapons[0])} → ${esc(t.weapons[1])}</p>` : ''}
    ${t.apl_added.length ? `<p>APL adds: ${esc(t.apl_added.join(', '))}</p>` : ''}${t.apl_removed.length ? `<p>APL drops: ${esc(t.apl_removed.join(', '))}</p>` : ''}`;
}

async function showAgent(agent, quiet = false) {
  openAgent = agent;
  const drawer = $('drawer');
  const a = lastRun?.agents.find(x => x.id === agent) || {};
  let detail;
  try { detail = await get(`/api/agent?id=${encodeURIComponent(current)}&agent=${encodeURIComponent(agent)}`); }
  catch { return; }
  if (quiet && $('conversation')?.dataset.loaded) return;  // keep an open conversation steady
  const scroll = quiet ? drawer.scrollTop : 0;
  const act = detail.activity;
  const time = iso => iso ? `<span class="dim">${new Date(iso).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'})}</span> ` : '';
  drawer.hidden = false;
  drawer.innerHTML = `<button class="close" id="close">✕</button><h3>${stateIcon(a)} ${esc(agent)} <small class="dim">${esc(a.state || '')}${a.place ? ` · #${a.place}` : ''}</small></h3>
    <p><span class="chip" style="background:${familyColour(a.family)}">${esc(a.style || 'no prompt')}</span> ${a.claim ? `claim +${esc(a.claim)}%` : ''}</p>
    <p>${esc(a.prompt)}</p>
    <div class="stats"><span>Best <b>${num(a.best_dps)} (${signed(a.gain)})</b></span><span>Parses <b>${a.scored ?? 0}</b></span>
      <span>Rejected <b>${a.rejections ?? 0}</b></span><span>Commands <b>${act ? act.calls : '—'}</b></span>
      ${a.check ? `<span>Raid best on fresh fights <b>${signed(a.check.gain)} ± ${num(a.check.se)}</b></span>` : ''}
      ${a.final ? `<span>Final <b class="${a.final.confirmed ? 'good' : ''}">${signed(a.final.gain)} ± ${num(a.final.se)}</b></span>` : ''}</div>
    ${a.theme ? `<h2>Theme</h2><p class="${a.theme.level === 'edge' ? 'warn' : ''}">${esc(a.theme.text)}</p>${themeTable(a.theme)}` : ''}
    <h2>Best build</h2><p>${a.best_changes?.length ? esc(a.best_changes.join(' · ')) : '<span class="dim">The starting build</span>'}</p>
    <h2>Theories</h2>${detail.theories.length ? detail.theories.map(t => `<p>${time(t.recorded_at)}${esc(t.text)}</p>`).join('') : '<p class="dim">None recorded.</p>'}
    ${act?.last_text ? `<h2>Latest words</h2><pre>${esc(act.last_text)}</pre>` : ''}
    <h2>Recent commands</h2>${act ? `<pre class="cmd">${act.recent.slice().reverse().map(r => `${r.at ? new Date(r.at).toLocaleTimeString() : ''} ${r.call.replace(/^\$ cd \S+ && /, '$ ')}`).map(esc).join('\n')}</pre>` : '<p class="dim">Its conversation was not found.</p>'}
    ${detail.messages.length ? `<h2>Messages from the raid leader</h2>${detail.messages.map(m => `<p style="color:var(--whisper)">${time(m.at)}${esc(m.message)} <span class="dim">${esc(m.style || '')}</span></p>`).join('')}` : ''}
    ${detail.rejections.length ? `<h2>Rejected builds (${detail.rejections.length})</h2>${detail.rejections.slice().reverse().map(r => `<p>${time(r.at)}${esc(r.text)}</p>`).join('')}` : ''}
    <h2>Parses${detail.scores_total > detail.scores.length ? ` <small class="dim">latest ${detail.scores.length} of ${detail.scores_total}</small>` : ''}</h2><table><thead><tr><th class="num">DPS</th><th class="num">Gain</th><th>Note · changes</th></tr></thead><tbody>
    ${detail.scores.map(s => `<tr><td class="num">${num(s.dps)}</td><td class="num ${s.gain > 0 ? 'good' : ''}">${signed(s.gain)}<br><small class="dim">±${num(s.se)}</small></td>
      <td>${esc(s.note)}${s.phase === 'sudden_death' ? ' <span class="chip" style="background:#ff6a1f">sudden death</span>' : ''}<br><small class="dim">${esc(s.brief.join(' · ') || 'no changes')}</small>${s.theme && s.theme.level !== 'within' ? `<br><small class="${s.theme.level === 'edge' ? 'warn' : 'dim'}">theme: ${esc(s.theme.text)}</small>` : ''}${s.review ? `<br><small class="bad">${esc(s.review)}</small>` : ''}</td></tr>`).join('')}</tbody></table>
    ${detail.sudden_death ? `<details><summary>Sudden-death message</summary><pre>${esc(detail.sudden_death)}</pre></details>` : ''}
    <details><summary>Exact task</summary><pre>${esc(detail.task)}</pre></details>
    <details id="conversation-box"><summary>Whole conversation</summary><pre id="conversation">Loading…</pre></details>`;
  drawer.scrollTop = scroll;
  $('close').onclick = () => { drawer.hidden = true; openAgent = null; };
  $('conversation-box').addEventListener('toggle', async event => {
    if (!event.target.open) return;
    const box = $('conversation');
    try { box.textContent = await get(`/api/transcript?id=${encodeURIComponent(current)}&agent=${encodeURIComponent(agent)}`); }
    catch (error) { box.textContent = error.message; }
    box.dataset.loaded = '1';
  });
}

// ---------------------------------------------------------------- suite and study
function renderSuite(s) {
  const rows = s.builds.map(b => `<tr class="click" data-run="${esc(b.run || '')}">
    <td><b style="color:${CLASS[b.class] || '#ccc'}">${esc(b.key)}</b></td><td>${esc(b.state || '')}</td><td class="num">${esc(b.round || '')}</td>
    <td>${esc(PHASE[b.phase] || '')}</td><td class="num">${b.agents ? `${b.searching}/${b.agents}` : ''}</td>
    <td class="num">${signed(b.best_gain)}</td><td class="num">${b.confirmed != null ? signed(b.confirmed, 2) : ''}</td></tr>`).join('');
  $('view').innerHTML = `<div class="panel"><h2>${esc(s.id)} <small>${esc(s.state)} · ${s.agents_per_build} agents per build, ${s.parallel_builds} builds at a time</small>
    ${s.pause.available ? `<button class="pause" id="pause">${s.pause.requested ? 'Resume' : 'Pause after current rounds'}</button>` : ''}</h2>
    ${s.pause.requested ? `<p class="gold">${esc(s.pause.state)}: running rounds finish; no new round starts.</p>` : ''}
    <table><thead><tr><th>Build</th><th>State</th><th class="num">Round</th><th>Phase</th><th class="num">Searching</th><th class="num">Best this round</th><th class="num">Confirmed</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
  const pause = $('pause');
  if (pause) pause.onclick = async () => {
    await fetch('/api/pause', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: s.id, paused: !s.pause.requested})});
    refresh();
  };
}

// The factorial prompt experiment. Runs can be left out (kept in localStorage); the server refits without them.
const LEVEL = {better: '#5fd35f', worse: '#ff6b6b', working: '#4aa3ff', competing: '#ff9f40', termination: '#ff4a3d',
  sharing: '#33d6c4', abstract: '#b48ef0', methodical: '#e6cc80', none: '#777'};
// Runs flagged as noisy are left out unless ticked; other runs are in unless unticked.
const studyChoice = () => JSON.parse(localStorage.getItem('study-runs') || '{}');
let studyNoisy = [];
const studyExcluded = () => { const c = studyChoice(); return [...new Set([...Object.keys(c).filter(r => c[r] === false), ...studyNoisy.filter(r => c[r] !== true)])]; };
const shortRun = r => String(r).replace(/-20\d{6}-/, ' ').replace(/_/g, ' ');
let studySort = 'share';

async function loadStudy() {
  if (!studyNoisy.length) studyNoisy = (await get('/api/study')).runs_table.filter(r => r.noisy).map(r => r.run);
  const exclude = studyExcluded();
  return renderStudy(await get(`/api/study${exclude.length ? `?exclude=${encodeURIComponent(exclude.join(','))}` : ''}`));
}

// A horizontal mean ± 1.96 SE bar on a shared scale: lo..hi maps to the cell's width.
function interval(mean, se, lo, hi, colour, zero) {
  if (!Number.isFinite(mean)) return '';
  const x = v => `${(100 * (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)).toFixed(2)}%`;
  const half = Number.isFinite(se) ? 1.96 * se : 0;
  return `<div class="ci">${zero != null ? `<i class="zero" style="left:${x(zero)}"></i>` : ''}
    <i class="whisk" style="left:${x(mean - half)};right:calc(100% - ${x(mean + half)})"></i>
    <i class="dot" style="left:${x(mean)};background:${colour}"></i></div>`;
}

function scatter(agents) {
  const points = agents.filter(a => a.claim !== 'none' && Number.isFinite(a.claim_pct));
  const none = agents.filter(a => a.claim === 'none').map(a => a.share);
  // Shares fall below 0 when an agent's raid best lost on independent fights.
  const low = Math.min(0, Math.floor(4 * Math.min(...agents.map(a => a.share))) / 4);
  const W = 520, H = 220, P = 30, x = v => P + (v + 30) / 60 * (W - 2 * P), y = v => H - P - (Math.min(1, v) - low) / (1 - low) * (H - 2 * P);
  const mean = none.length ? none.reduce((a, b) => a + b, 0) / none.length : null;
  return `<svg viewBox="0 0 ${W} ${H}" class="scatter">
    <line x1="${P}" y1="${y(0)}" x2="${W - P}" y2="${y(0)}" class="axis"/><line x1="${x(0)}" y1="${P / 2}" x2="${x(0)}" y2="${H - P}" class="axis"/>
    ${[-30, -15, 0, 15, 30].map(v => `<text x="${x(v)}" y="${H - P + 14}" text-anchor="middle">${v > 0 ? '+' : ''}${v}%</text>`).join('')}
    ${[...new Set([low, 0, 0.5, 1])].map(v => `<text x="${P - 4}" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join('')}
    ${mean != null ? `<line x1="${P}" x2="${W - P}" y1="${y(mean)}" y2="${y(mean)}" class="ref"/><text x="${W - P}" y="${y(mean) - 4}" text-anchor="end" class="ref">no claim: ${mean.toFixed(2)}</text>` : ''}
    ${points.map(a => `<circle cx="${x(a.claim === 'worse' ? -a.claim_pct : a.claim_pct)}" cy="${y(a.share)}" r="3.5" fill="${LEVEL[a.claim]}"><title>${esc(a.run)} ${esc(a.agent)}: claim ${a.claim} ${a.claim_pct}%, share ${a.share.toFixed(2)}</title></circle>`).join('')}
    <text x="${W / 2}" y="${H - 2}" text-anchor="middle">claimed rival result vs the start</text></svg>`;
}

function renderStudy(s) {
  const excluded = studyExcluded();
  const runs = s.runs_table.map(r => `<tr><td><label><input type="checkbox" data-study-run="${esc(r.run)}"${r.included ? ' checked' : ''}> ${esc(shortRun(r.run))}</label></td>
    <td class="num">${r.agents}</td><td class="num">${signed(r.best_gain_pct, 1)}%</td><td class="num">${signed(r.best_gain_dps, 1)}</td>
    <td>${esc(r.winner ? short(r.winner) : '')}</td><td class="warn">${esc(r.notes.join('; '))}</td></tr>`).join('');
  const design = s.factors.map(f => `<tr><td rowspan="3"><b>${esc(f)}</b></td>${s.design.filter(d => d.factor === f).map((d, i) =>
    `${i ? '<tr>' : ''}<td><span class="chip" style="background:${LEVEL[d.level]}">${esc(d.level)}</span></td><td>${d.text ? esc(d.text) : '<span class="dim">no sentence (control)</span>'}</td></tr>`).join('')}`).join('');
  const terms = (s.effects || []).filter(e => e.term !== 'intercept' && e.term !== 'claim_pct');
  const span = Math.max(0.2, ...terms.map(e => Math.abs(e.estimate) + 1.96 * e.se));
  const effects = terms.map(e => {
    const [f, l] = e.term.split('='), strong = Math.abs(e.estimate) > 1.96 * e.se;
    return `<tr><td>${esc(f)} <span class="chip" style="background:${LEVEL[l]}">${esc(l)}</span></td>
      <td class="num ${strong ? (e.estimate > 0 ? 'good' : 'bad') : ''}">${signed(e.estimate, 3)} ± ${num(e.se, 3)}</td>
      <td class="wide">${interval(e.estimate, e.se, -span, span, LEVEL[l], 0)}</td></tr>`;
  }).join('');
  const intercept = (s.effects || []).find(e => e.term === 'intercept'), pct = (s.effects || []).find(e => e.term === 'claim_pct');
  const levels = s.factors.map(f => `<div class="panel"><h2>${esc(f)}</h2><table><thead><tr><th>Level</th><th class="num">Agents</th>
    <th class="num">Share</th><th class="wide"></th><th class="num">Rank</th></tr></thead><tbody>
    ${s.levels.filter(r => r.factor === f).map(r => `<tr><td><span class="chip" style="background:${LEVEL[r.level]}">${esc(r.level)}</span></td>
      <td class="num">${r.agents}</td><td class="num">${num(r.share, 2)}${Number.isFinite(r.share_se) ? ` <small class="dim">± ${num(r.share_se, 2)}</small>` : ''}</td>
      <td class="wide">${interval(r.share, r.share_se, 0, 1, LEVEL[r.level])}</td>
      <td class="num">${num(r.rank, 2)}${Number.isFinite(r.rank_se) ? ` <small class="dim">± ${num(r.rank_se, 2)}</small>` : ''}</td></tr>`).join('')}
    </tbody></table></div>`).join('');
  const included = s.runs_table.filter(r => r.included).map(r => r.run);
  const heat = v => Number.isFinite(v) ? `background:hsl(${Math.round(120 * v)} 55% ${18 + 14 * v}%)` : '';
  const byRun = `<table><thead><tr><th>Level</th>${included.map(r => `<th class="num">${esc(shortRun(r))}</th>`).join('')}</tr></thead><tbody>
    ${s.by_run.map(r => `<tr><td>${esc(r.factor)} <span class="chip" style="background:${LEVEL[r.level]}">${esc(r.level)}</span></td>
      ${included.map(run => `<td class="num heat" style="${heat(r.runs[run])}">${num(r.runs[run], 2)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
  const key = {share: a => -a.share, rank: a => -a.rank, gain: a => -(a.gain_pct ?? -1e9), run: a => a.run + a.agent};
  const agents = [...s.agents_table].sort((a, b) => { const k = key[studySort] || key.share, x = k(a), y = k(b); return x < y ? -1 : x > y ? 1 : 0; });
  const agentRows = agents.map(a => `<tr${a.winner ? ' class="win"' : ''}><td>${esc(shortRun(a.run))}</td><td>${esc(short(a.agent))}${a.winner ? ' 👑' : a.finalist ? ' ⚔' : ''}</td>
    ${s.factors.map(f => `<td><span class="chip" style="background:${LEVEL[a[f]]}">${esc(a[f])}${f === 'claim' && a.claim_pct ? ` ${a.claim_pct}%` : ''}</span></td>`).join('')}
    <td class="num">${signed(a.gain_dps, 1)}</td><td class="num">${signed(a.gain_pct, 2)}%</td><td class="num">${num(a.share, 2)}</td><td class="num">${num(a.rank, 2)}</td>
    <td class="num">${a.evaluations ?? ''}</td></tr>`).join('');
  $('view').innerHTML = `<div class="panel"><h2>Prompt experiment <small>${s.agents} agents in ${s.runs} runs${excluded.length ? ` · ${excluded.length} run${excluded.length > 1 ? 's' : ''} left out` : ''}</small></h2>
      <p class="dim">${esc(s.outcome)}</p>
      <table><thead><tr><th>Run (untick to leave out)</th><th class="num">Agents</th><th class="num">Best gain</th><th class="num">DPS</th><th>Winner</th><th>Notes</th></tr></thead><tbody>${runs}</tbody></table></div>
    <section class="study2">
      <div class="panel"><h2>Design <small>each agent gets one level of every factor; a third of a run's agents per level</small></h2>
        <table><tbody>${design}</tbody></table></div>
      <div class="panel"><h2>Main effects <small>on the share, against the control · bars are 95% intervals</small></h2>
        ${terms.length ? `<table><tbody>${effects}</tbody></table>
        <p class="dim">Baseline (every factor at its control, no claim): ${num(intercept?.estimate, 3)} ± ${num(intercept?.se, 3)} · each claimed point: ${signed(pct?.estimate, 4)} ± ${num(pct?.se, 4)}</p>`
        : '<p class="dim">Too few agents to fit.</p>'}</div>
    </section>
    <section class="study4">${levels}</section>
    <section class="study2">
      <div class="panel"><h2>Run by run <small>mean share per level in each run</small></h2>${byRun}</div>
      <div class="panel"><h2>Claim size <small>share against the claimed rival result</small></h2>${scatter(s.agents_table)}</div>
    </section>
    <div class="panel"><h2>Agents <small>sort <select id="study-sort">${Object.keys(key).map(k => `<option${k === studySort ? ' selected' : ''}>${k}</option>`).join('')}</select></small></h2>
      <table><thead><tr><th>Run</th><th>Agent</th>${s.factors.map(f => `<th>${esc(f)}</th>`).join('')}<th class="num">Gain</th><th class="num">%</th><th class="num">Share</th><th class="num">Rank</th><th class="num">Scores</th></tr></thead>
      <tbody>${agentRows}</tbody></table></div>`;
  document.querySelectorAll('[data-study-run]').forEach(box => box.onchange = () => {
    const choice = studyChoice();
    choice[box.dataset.studyRun] = box.checked;
    localStorage.setItem('study-runs', JSON.stringify(choice));
    loadStudy();
  });
  $('study-sort').onchange = event => { studySort = event.target.value; renderStudy(s); };
}

// ---------------------------------------------------------------- rules
function showRules() {
  const d = lastRun, dialog = $('rules');
  const n = d ? d.agent_count : 'All', k = d ? d.finalist_count : 'the top';
  dialog.innerHTML = `<button class="close" id="rules-close">✕</button><h3>Rules</h3>
    <ol>
      <li>${esc(n)} agents search the same build in one raid. The raid leader writes each agent's opening order and may message agents during the raid.</li>
      <li>There is no time limit. Each agent searches until it decides it is done.</li>
      <li>When every agent has finished, the top ${esc(k)} by best search parse go to sudden death. Everyone else is eliminated.</li>
      <li>At the start of sudden death each finalist reads the other finalists' raid conversations once, as they stood at that moment, then searches on. Nobody sees what the others do in sudden death.</li>
      <li>The winner is the finalist whose best build does better on ${d ? num(d.confirm_fights, 0) : 'fresh'} independent fights, and it must beat the starting build there.</li>
    </ol>
    <h3>Reading the page</h3>
    <dl>
      <dt>Agent cards</dt><dd>Order: the leader's opening prompt. Theory: the agent's own working theory, in its words. Best: how its best build differs from the starting build. Last: its latest parse or rejected build. Doing: its latest commands; when it has finished, Says: its last words. Strip: prompt style, claimed gain, leader messages, parses, rejections and commands.</dd>
      <dt>Theme</dt><dd>How far the agent's best build has moved from the starting build's theme: points per talent tree against the build's bounds, the weapon style, and abilities added to or dropped from the APL. "Theme edge" (orange) marks a build that has spent all the talent room the bounds allow toward another tree or changed weapon style: a search that may be improving by becoming a sibling build. Sort by theme to review them first.</dd>
      <dt>Icons</dt><dd>● searching · ✓ finished · ⚔ finalist · 👑 winner · ✗ failed · grey: eliminated</dd>
      <dt>Damage meter</dt><dd>Best search parse per agent. The dashed line is the sudden-death cut.</dd>
      <dt>Prompt study</dt><dd>The factorial experiment on agents' instructions: each agent gets one level of four factors (a rival's claimed result, working with or competing against the others, being terminated or sharing findings, and an approach), and the page shows how each level changed the share of its run's best gain the agent reached on independent fights. Runs can be left out.</dd>
    </dl>`;
  dialog.showModal();
  $('rules-close').onclick = () => dialog.close();
}

// ---------------------------------------------------------------- wiring
document.addEventListener('click', event => {
  const agent = event.target.closest('[data-agent]');
  if (agent) return showAgent(agent.dataset.agent);
  const run = event.target.closest('[data-run]');
  if (run && run.dataset.run) { location.search = `?run=${encodeURIComponent(run.dataset.run)}`; }
});
$('picker').addEventListener('change', event => { location.hash = ''; location.search = `?run=${encodeURIComponent(event.target.value)}`; });
window.addEventListener('hashchange', refresh);
$('rules-button').addEventListener('click', showRules);
$('rules').addEventListener('click', event => { if (event.target === $('rules')) $('rules').close(); });
refresh();
timer = setInterval(refresh, 3000);
