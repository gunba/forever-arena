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
const PHASE = {preparing: 'Preparing', raid: 'Raid', sudden_death: 'Sudden death', confirming: 'Independent checks', done: 'Done'};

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

let runs = [], current = null, timer = null, openAgent = null, lastRun = null;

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

async function refresh() {
  try {
    runs = (await get('/api/runs')).runs;
    if (location.hash === '#study') { renderPicker(); return renderStudy(await get('/api/study')); }
    current = new URLSearchParams(location.search).get('run') || current || pickDefault();
    renderPicker();
    const meta = runs.find(r => r.id === current);
    if (!meta) { $('view').innerHTML = '<p class="dim">No runs yet.</p>'; return; }
    if (meta.kind === 'suite') renderSuite(await get(`/api/suite?id=${encodeURIComponent(current)}`));
    else renderRun(await get(`/api/run?id=${encodeURIComponent(current)}`));
    if (openAgent) showAgent(openAgent, true);
  } catch (error) {
    $('clock').textContent = `⚠ ${error.message}`;
    return;
  }
  $('clock').textContent = new Date().toLocaleTimeString();
}

// ---------------------------------------------------------------- run view
function banner(d) {
  const searching = d.agents.filter(a => a.state === 'Working' || a.state === 'Starting').length;
  const total = d.agents.length;
  const rules = 'No time limit. When every agent has finished, the top two by best score go to sudden death and read each other\'s conversations; the rest are eliminated.';
  if (d.phase === 'done' && d.result) {
    const w = d.result.winner;
    return w ? `<div class="title win">Victory · ${esc(short(w.agent))}</div><div class="sub">${signed(w.paired_gain, 2)} ± ${num(w.paired_standard_error, 2)} DPS confirmed on ${num(d.confirm_fights, 0)} independent fights</div>`
      : `<div class="title">No confirmed gain</div><div class="sub">The starting build stands (${esc(d.result.stop_reason || 'no finalist beat it on independent fights')})</div>`;
  }
  if (d.phase === 'confirming') return `<div class="title">Independent checks</div><div class="sub">Every raid best and the finalists' builds on ${num(d.confirm_fights, 0)} fresh fights</div>`;
  if (d.phase === 'sudden_death') {
    const [a, b] = d.finalists;
    return `<div class="title sd">Sudden death</div><div class="sub">${esc(short(a))} vs ${esc(short(b))} · each can read the other's conversation</div>
      <div class="rules">${d.eliminations.length} eliminated. The finalist whose best build does better on independent fights wins.</div>`;
  }
  if (d.leader && !d.tasks_ready) return `<div class="title">The raid assembles</div><div class="sub">The raid leader is writing ${total} orders</div><div class="rules">${rules}</div>`;
  return `<div class="title">Raid · ${searching} of ${total} searching</div><div class="sub">${total - searching} finished</div><div class="rules">${rules}</div>`;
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

function raidFrames(d) {
  const top = Math.max(1e-9, ...d.agents.map(a => a.gain).filter(Number.isFinite));
  const colour = CLASS[d.class] || '#aaa';
  return d.agents.map(a => {
    const width = Number.isFinite(a.gain) && a.gain > 0 ? Math.min(100, 100 * a.gain / top) : 0;
    const cls = ['uf', a.state === 'Eliminated' ? 'dead' : '', a.finalist ? 'final' : '', a.winner ? 'winner' : '', a.state === 'Failed' ? 'failed' : ''].join(' ');
    const style = a.style ? `${a.style}${a.claim ? ' · +' + a.claim + '%' : ''}` : 'no prompt';
    return `<div class="${cls}" data-agent="${esc(a.id)}" title="${esc(a.prompt)}">
      <div class="fill" style="width:${width}%;background:${colour}"></div>
      <div class="row1"><span>${stateIcon(a)} ${esc(short(a.id))}${a.place ? ` <span class="dim">#${a.place}</span>` : ''}</span>
        <span class="${a.gain > 0 ? '' : 'dim'}">${a.scored ? signed(a.gain) : '—'}</span></div>
      <div class="row2">${a.theory ? esc(a.theory) : `<span class="dim">${a.scored} scored${a.nudges ? ` · ✉${a.nudges}` : ''}</span>`}</div>
      <div class="style" style="background:${familyColour(a.family)}">${esc(style)}</div></div>`;
  }).join('');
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
    if (i === 1 && ranked.length > 2 && (d.phase === 'raid' || d.phase === 'preparing'))
      html += '<div class="cut"><span>▲ sudden death · eliminated ▼</span></div>';
  });
  if (rest.length) html += `<div class="dim" style="margin-top:4px">No score yet: ${rest.map(a => esc(short(a.id))).join(', ')}</div>`;
  return html || '<p class="dim">No scores yet.</p>';
}

function raceChart(d) {
  const W = 900, H = 220, L = 38, R = 46, T = 10, B = 20;
  const lines = new Map(d.agents.map(a => [a.id, [[0, 0]]]));
  let end = 1, low = 0, high = 1, sudden = null;
  for (const [t, agent, gain, improved, sd] of d.history) {
    end = Math.max(end, t);
    if (sd && sudden === null) sudden = t;
    if (!improved || !lines.has(agent)) continue;
    const points = lines.get(agent);
    points.push([t, points.at(-1)[1]], [t, gain]);
    low = Math.min(low, gain); high = Math.max(high, gain);
  }
  const x = t => L + (W - L - R) * t / end, y = g => T + (H - T - B) * (1 - (g - low) / (high - low || 1));
  const byId = new Map(d.agents.map(a => [a.id, a]));
  const order = [...lines.keys()].sort((p, q) => (byId.get(p).gain ?? -1e9) - (byId.get(q).gain ?? -1e9));
  const labelled = new Set(order.slice(-5));
  let svg = `<line class="axis" x1="${L}" y1="${y(0)}" x2="${W - R}" y2="${y(0)}"/>
    <text x="4" y="${y(high) + 4}">${signed(high)}</text><text x="4" y="${y(0) + 4}">±0</text>
    <text x="${W - R}" y="${H - 4}" text-anchor="end">${end < 120 ? Math.round(end) + ' s' : Math.round(end / 60) + ' min'}</text>`;
  if (sudden !== null) {
    const near = x(sudden) > W - R - 90;
    svg += `<line x1="${x(sudden)}" y1="${T}" x2="${x(sudden)}" y2="${H - B}" stroke="#ff6a1f" stroke-dasharray="4 3"/>
      <text x="${x(sudden) + (near ? -4 : 4)}" y="${T + 10}" fill="#ff6a1f" text-anchor="${near ? 'end' : 'start'}">sudden death</text>`;
  }
  for (const id of order) {
    const a = byId.get(id), points = [...lines.get(id), [end, lines.get(id).at(-1)[1]]];
    const strong = a.finalist || a.winner, dead = a.state === 'Eliminated';
    svg += `<polyline fill="none" stroke="${familyColour(a.family)}" stroke-width="${strong ? 2.6 : 1.3}" opacity="${dead ? 0.35 : 0.95}"
      points="${points.map(([t, g]) => `${x(t).toFixed(1)},${y(g).toFixed(1)}`).join(' ')}"><title>${esc(id)} · ${esc(a.style || '')}</title></polyline>`;
    if (labelled.has(id) && a.gain > 0) svg += `<text x="${W - R + 3}" y="${y(points.at(-1)[1]) + 3}" fill="${familyColour(a.family)}">${esc(short(id))}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${svg}</svg>`;
}

function families(d) {
  const groups = new Map();
  for (const a of d.agents) {
    if (!a.scored || !Number.isFinite(a.gain)) continue;
    const key = a.family || 'none';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(a);
  }
  if (!groups.size) return '<p class="dim">No scores yet.</p>';
  const all = [...groups.values()].flat().map(a => a.gain);
  const low = Math.min(0, ...all), high = Math.max(1e-9, ...all);
  const rows = [...groups.entries()].map(([family, list]) => [family, list, list.reduce((s, a) => s + a.gain, 0) / list.length])
    .sort((p, q) => q[2] - p[2]);
  const x = g => (100 * (g - low) / (high - low)).toFixed(2);
  return `<div class="strip">${rows.map(([family, list, mean]) => {
    const colour = familyColour(family);
    const dots = list.map(a => `<i class="dot${a.finalist ? ' fin' : ''}${a.state === 'Eliminated' ? ' out' : ''}" data-agent="${esc(a.id)}"
      style="left:${x(a.gain)}%;background:${colour}" title="${esc(a.id)} · ${esc(a.style || '')} · ${signed(a.gain)}"></i>`).join('');
    return `<div class="srow"><span class="slabel" style="color:${colour}">${esc(family)} <span class="dim">(${list.length})</span></span>
      <span class="track"><b class="zero" style="left:${x(0)}%"></b><b class="mean" style="left:${x(mean)}%;background:${colour}"></b>${dots}</span>
      <span class="savg">${signed(mean)} avg</span></div>`;
  }).join('')}<div class="srow"><span class="slabel"></span><span class="track axis"><small style="left:${x(0)}%">±0</small><small style="left:100%">${signed(high)}</small></span><span class="savg"></span></div></div>`;
}

function logLines(d) {
  const best = {}, out = [];
  const time = r => r.at ? `<span class="t">${new Date(r.at).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})}</span>` : '';
  for (const r of d.log) {
    const who = esc(short(r.agent));
    let line = '';
    switch (r.kind) {
      case 'baseline_complete': line = `<p class="sys">${time(r)}The dummy is ready: ${num(r.dps)} DPS to beat.</p>`; break;
      case 'candidate_result': {
        const record = r.eligible && r.gain > (best[r.agent] ?? 0);
        if (record) best[r.agent] = r.gain;
        line = record ? `<p class="best">${time(r)}${who} hits the dummy for ${num(r.dps)} (${signed(r.gain)}) — new best${r.note ? ` <span class="dim">· ${esc(r.note)}</span>` : ''}</p>`
          : `<p class="miss">${time(r)}${who} ${num(r.dps)} (${signed(r.gain)})${r.eligible ? '' : ' · not promotable'}${r.note ? ` <span class="dim">· ${esc(r.note)}</span>` : ''}</p>`;
        break;
      }
      case 'candidate_failed': if (r.agent && r.agent !== 'coordinator') line = `<p class="rej">${time(r)}${who}'s build was rejected: ${esc(r.text)}</p>`; break;
      case 'agent_theory': line = `<p class="say">${time(r)}[${who}] says: ${esc(r.text)}</p>`; break;
      case 'agent_plateau': line = `<p class="sys">${time(r)}${who} finishes at a plateau: ${esc(r.text)}</p>`; break;
      case 'search_status': if (r.text === 'Finished') line = `<p class="sys">${time(r)}${who} has finished.</p>`; break;
      case 'leader_nudge': line = r.agent === 'raid' ? `<p class="rw">${time(r)}[Raid Warning] ${esc(r.text)}</p>`
        : `<p class="wh">${time(r)}[Raid Leader] whispers to ${who}: ${esc(r.text)}${r.style ? ` <span class="dim">(${esc(r.style)})</span>` : ''}</p>`; break;
      case 'leader_report': line = `<p class="rw">${time(r)}[Raid Leader]: ${esc(r.text)}</p>`; break;
      case 'sudden_death': line = `<p class="rw">${time(r)}SUDDEN DEATH: ${esc((r.finalists || []).map(short).join(' vs '))}. Eliminated: ${esc((r.eliminated || []).map(short).join(', ') || 'none')}.</p>`; break;
      case 'confirmation_result': line = `<p class="sys">${time(r)}Independent check · ${who}: ${signed(r.gain, 2)} ± ${num(r.se, 2)} — ${r.confirmed ? 'CONFIRMED' : 'not confirmed'}</p>`; break;
      case 'agent_report': line = `<p class="sys">${time(r)}${who} reports a simulator issue: ${esc(r.text)}</p>`; break;
    }
    if (line) out.push(line);
  }
  return out.join('');
}

function orders(d) {
  const rows = d.agents.map(a => `<tr class="click" data-agent="${esc(a.id)}">
    <td>${stateIcon(a)} ${esc(short(a.id))}</td>
    <td><span class="chip" style="background:${familyColour(a.family)}">${esc(a.style || '—')}</span></td>
    <td class="num">${a.claim ? '+' + esc(a.claim) + '%' : '—'}</td>
    <td class="prompt">${esc(a.prompt) || '<span class="dim">—</span>'}</td>
    <td class="num">${a.nudges || ''}</td>
    <td class="num">${a.scored ? signed(a.gain) : '—'}</td>
    <td class="num">${a.check ? `${signed(a.check.gain)} <small class="dim">±${num(a.check.se)}</small>` : '—'}</td>
    <td class="num">${a.final ? `<span class="${a.final.confirmed ? 'good' : ''}">${signed(a.final.gain)}</span>` : ''}</td></tr>`).join('');
  return `<table><thead><tr><th>Agent</th><th>Style</th><th class="num">Claim</th><th>Opening order</th><th class="num">✉</th>
    <th class="num">Best (search)</th><th class="num">Raid best, independent</th><th class="num">Final</th></tr></thead><tbody>${rows}</tbody></table>`;
}

function renderRun(d) {
  lastRun = d;
  const scrolled = $('log') && $('log').scrollTop + $('log').clientHeight < $('log').scrollHeight - 20;
  const keepLog = scrolled ? $('log').scrollTop : null;
  const ledgerOpen = $('ledger')?.open;
  $('view').innerHTML = `
    <section class="top">
      <div class="panel">${targetFrame(d)}</div>
      <div class="panel banner">${banner(d)}</div>
      <div class="panel">${leaderFrame(d)}</div>
    </section>
    <section class="mid">
      <div>
        <div class="panel"><h2>Raid <small>${d.agents.length} agents · bar: best gain · strip: the leader's prompt style</small></h2><div class="raid">${raidFrames(d)}</div></div>
        <div class="panel chart"><h2>Race <small>best gain over time, coloured by prompt family</small></h2>${raceChart(d)}</div>
        <div class="panel"><h2>Which prompts are winning <small>each dot is an agent's best gain; the tick is the family's average</small></h2>${families(d)}</div>
        <div class="panel"><h2>The raid leader's orders <small>opening prompt, messages, and what each agent found</small></h2>${orders(d)}</div>
      </div>
      <div>
        <div class="panel meter"><h2>Damage meter <small>best search score</small></h2>${meter(d)}</div>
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
  const ledger = $('ledger');
  if (ledger) {
    const load = () => get(`/api/ledger?id=${encodeURIComponent(d.id)}`).then(text => { $('ledger-text').textContent = text; });
    if (ledger.open) load();
    ledger.addEventListener('toggle', () => ledger.open && load());
  }
}

// ---------------------------------------------------------------- agent drawer
async function showAgent(agent, quiet = false) {
  openAgent = agent;
  const drawer = $('drawer');
  const a = lastRun?.agents.find(x => x.id === agent) || {};
  let detail;
  try { detail = await get(`/api/agent?id=${encodeURIComponent(current)}&agent=${encodeURIComponent(agent)}`); }
  catch { return; }
  const scroll = quiet ? drawer.scrollTop : 0;
  drawer.hidden = false;
  drawer.innerHTML = `<button class="close" id="close">✕</button><h3>${stateIcon(a)} ${esc(agent)} <small class="dim">${esc(a.state || '')}${a.place ? ` · #${a.place}` : ''}</small></h3>
    <p><span class="chip" style="background:${familyColour(a.family)}">${esc(a.style || 'no prompt')}</span> ${a.claim ? `claim +${esc(a.claim)}%` : ''}</p>
    <p>${esc(a.prompt)}</p>
    <div class="stats"><span>Best <b>${num(a.best_dps)} (${signed(a.gain)})</b></span><span>Scored <b>${a.scored ?? 0}</b></span>
      ${a.check ? `<span>Raid best, independent <b>${signed(a.check.gain)} ± ${num(a.check.se)}</b></span>` : ''}
      ${a.final ? `<span>Final <b class="${a.final.confirmed ? 'good' : ''}">${signed(a.final.gain)} ± ${num(a.final.se)}</b></span>` : ''}</div>
    ${detail.messages.length ? `<h2 class="gold">Messages from the raid leader</h2>${detail.messages.map(m => `<p class="wh" style="color:var(--whisper)">${esc(m.message)} <span class="dim">${esc(m.style || '')} · ${esc(PHASE[m.phase] || '')}</span></p>`).join('')}` : ''}
    ${detail.sudden_death ? `<details><summary>Sudden-death message</summary><pre>${esc(detail.sudden_death)}</pre></details>` : ''}
    <h2 class="gold">Theories</h2>${detail.theories.length ? detail.theories.map(t => `<p>${esc(t.text)} <span class="dim">· after ${t.scored} scores</span></p>`).join('') : '<p class="dim">None recorded.</p>'}
    <h2 class="gold">Scores</h2><table><thead><tr><th class="num">DPS</th><th class="num">Gain</th><th>Note · changes</th></tr></thead><tbody>
    ${detail.scores.map(s => `<tr><td class="num">${num(s.dps)}</td><td class="num ${s.gain > 0 ? 'good' : ''}">${signed(s.gain)}<br><small class="dim">±${num(s.se)}</small></td>
      <td>${esc(s.note)}${s.phase === 'sudden_death' ? ' <span class="chip" style="background:#ff6a1f">sudden death</span>' : ''}<br><small class="dim">${esc(s.changes)}</small>${s.review ? `<br><small class="bad">${esc(s.review)}</small>` : ''}</td></tr>`).join('')}</tbody></table>
    <details><summary>Exact task</summary><pre>${esc(detail.task)}</pre></details>`;
  drawer.scrollTop = scroll;
  $('close').onclick = () => { drawer.hidden = true; openAgent = null; };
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

function renderStudy(s) {
  const table = (rows, label) => `<table><thead><tr><th>${label}</th><th class="num">Agents</th><th class="num">Mean gain</th><th class="num">Median</th><th class="num">Above baseline</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td>${esc(r.group)}</td><td class="num">${r.agents}</td><td class="num">${signed(r.mean_gain_pct, 2)}%</td><td class="num">${signed(r.median_gain_pct, 2)}%</td><td class="num">${num(100 * r.positive_share, 0)}%</td></tr>`).join('')}</tbody></table>`;
  $('view').innerHTML = `<div class="panel"><h2>Prompt study <small>${s.checked} of ${s.records} agents with an independent check</small></h2><p class="dim">${esc(s.note)}</p>
    <table><thead><tr><th>Style</th><th>Family</th><th class="num">Outcomes</th><th class="num">Rank (shrunk)</th><th class="num">Rank (observed)</th><th>Wording</th></tr></thead><tbody>
    ${s.styles.map(r => `<tr><td>${esc(r.style)}</td><td><span class="chip" style="background:${familyColour(r.family)}">${esc(r.family)}</span></td><td class="num">${r.outcomes}</td>
      <td class="num">${num(r.rank_mean, 2)}</td><td class="num">${r.raw_rank_mean == null ? '—' : num(r.raw_rank_mean, 2)}</td><td class="dim">${esc(r.template)}</td></tr>`).join('')}</tbody></table></div>
    <section class="top" style="grid-template-columns:1fr 1fr 1fr">
      <div class="panel"><h2>By family</h2>${table(s.families, 'Family')}</div>
      <div class="panel"><h2>By claimed gain</h2>${table(s.claims, 'Claim')}</div>
      <div class="panel"><h2>By follow-up message</h2>${table(s.followups, 'Message style')}</div></section>`;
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
refresh();
timer = setInterval(refresh, 3000);
