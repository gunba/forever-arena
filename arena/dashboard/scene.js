// 8-bit arena scenes. Each search round is drawn as a fight: the agents, in the build's class colours, attack the
// reference boss; every scored candidate is a hit with its DPS as combat text, theories are speech bubbles, the round
// leader whispers from a rock, and an eliminated agent is burned by the boss and left as a tombstone. The scene only
// shows recorded events; the measured results stay in the panels below it.

const W = 320, H = 128, GROUND = 112, FPS = 12;
const OUTLINE = '#1a1410', SKIN = '#f1c9a5';
const PALETTES = {
  Warrior: {a: '#8a8f99', b: '#6b4a2b', h: '#5a5f6a', w: '#d8dce4', g: '#d8dce4', bolt: '#e8e8e8'},
  Paladin: {a: '#e8c86a', b: '#f58cba', h: '#c0c4cc', w: '#f6eeb0', g: '#fff4a0', bolt: '#fff4a0'},
  Hunter: {a: '#4f7a3a', b: '#8a6a3a', h: '#3d5a2a', w: '#a07040', g: '#c09060', bolt: '#c8a070'},
  Rogue: {a: '#3a3a46', b: '#7a2a2a', h: '#26262e', w: '#c8c8d0', g: '#c8c8d0', bolt: '#d0d0d8'},
  Priest: {a: '#f2f2f2', b: '#c8b060', h: '#e8d8a0', w: '#d8c070', g: '#fff8c0', bolt: '#fff8c0'},
  Shaman: {a: '#2a5fb0', b: '#a07040', h: '#3a2a1a', w: '#8a6030', g: '#7ab0ff', bolt: '#7ab0ff'},
  Mage: {a: '#4a6fd8', b: '#b0c8ff', h: '#3050a0', w: '#8a6030', g: '#7ff0ff', bolt: '#7ff0ff'},
  Warlock: {a: '#6a3a8a', b: '#2a1a3a', h: '#40205a', w: '#5a3a2a', g: '#80ff60', bolt: '#80ff60'},
  Druid: {a: '#7a4a20', b: '#d07a20', h: '#4a8a3a', w: '#8a6030', g: '#90e060', bolt: '#ffb040'},
};
const DEFAULT_PALETTE = PALETTES.Warrior;

// Sprites face right. k outline, s skin, h hair or helm, a and b armour, w weapon, g weapon tip.
const BODY = [
  '...kkkkk..g.',
  '..khhhhhk.w.',
  '.khhhhhhhkw.',
  '.khsssssskw.',
  '.kssksskskw.',
  '..ksssssk.w.',
  '...kaaak..w.',
  '..kaaaaak.w.',
  '.kaabbbaaks.',
  '.ksaaaaaak..',
  '..kaaaaak...',
  '..kbbkbbk...',
  '..kbk.kbk...',
  '..kkk.kkk...',
];
const ATTACK = BODY.map((row, i) => (i <= 7 ? row.slice(0, 10) + '..' : row) + '..').map((row, i) =>
  i === 8 ? '.kaabbbaakswwg' : row);
const CHEER = BODY.map((row, i) => i === 9 ? '.k.aaaaaak..' : i === 6 ? 's..kaaak..w.' : i === 7 ? 'sk.kaaaak.w.' : row);
const TOMB = [
  '..kkkkkk..',
  '.kggggggk.',
  'kggggggggk',
  'kgkkgkgkgk',
  'kgkgkkgkgk',
  'kggggggggk',
  'kggggggggk',
  'kggggggggk',
  'kkkkkkkkkk',
];
const SKULL = ['.kkkk.', 'kwwwwk', 'wrwwrw', 'kwwwwk', '.wkwk.'];
const LEADER = [
  '..y.y.y.......',
  '..yyyyy.......',
  '.kyyyyyk.....m',
  '.kssssssk..mmm',
  '.kskssksk.mmmm',
  '.ksswwsskmmmmm',
  '..kssssk..mmmm',
  '...kkkk.....mm',
  '.bkaaaakb.....',
  'bbaaaaaabb....',
  '.kaabbaak.....',
  '.ksaaaaask....',
  '..kaaaak......',
  '..kbbkbbk.....',
  '..kbk.kbk.....',
  '..kkk.kkk.....',
];
const LEADER_COLOURS = {k: OUTLINE, s: '#5a9a3a', y: '#f2c230', w: '#f4f0e0', a: '#9a2020', b: '#2a2a2a', m: '#9aa0aa'};

function sprite(ctx, rows, x, y, colours) {
  for (let r = 0; r < rows.length; r++) {
    const row = rows[r];
    for (let c = 0; c < row.length; c++) {
      const colour = colours[row[c]];
      if (colour) { ctx.fillStyle = colour; ctx.fillRect(x + c, y + r, 1, 1); }
    }
  }
}

function heroColours(palette, tint) {
  return {k: OUTLINE, s: tint || SKIN, h: palette.h, a: tint || palette.a, b: palette.b, w: palette.w, g: palette.g};
}

function background() {
  const canvas = document.createElement('canvas');
  canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d');
  const sky = ['#0b0f24', '#121836', '#1a2046', '#252a58', '#33306a', '#46376e'];
  sky.forEach((colour, i) => { ctx.fillStyle = colour; ctx.fillRect(0, i * 12, W, 12); });
  for (let i = 0; i < 6; i++) {               // dithered band edges
    ctx.fillStyle = sky[i + 1] || sky[i];
    for (let x = (i % 2); x < W; x += 2) ctx.fillRect(x, i * 12 + 11, 1, 1);
  }
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  ctx.fillStyle = '#d8d8f0';
  for (let i = 0; i < 40; i++) ctx.fillRect(Math.floor(random() * W), Math.floor(random() * 50), 1, 1);
  ctx.fillStyle = '#f4f0d0'; ctx.fillRect(272, 10, 8, 8); ctx.fillRect(271, 11, 10, 6); ctx.fillRect(273, 9, 6, 10);
  ctx.fillStyle = '#d8d0a8'; ctx.fillRect(275, 12, 2, 2); ctx.fillRect(278, 15, 1, 1);
  ctx.fillStyle = '#2a2440';                  // mountains
  for (let x = 0; x < W; x++) {
    const h = 18 + Math.round(10 * Math.sin(x / 23) + 6 * Math.sin(x / 9 + 1));
    ctx.fillRect(x, 78 - h, 1, h);
  }
  ctx.fillStyle = '#4a4458';                  // arena wall with crenellations
  ctx.fillRect(0, 72, W, 22);
  ctx.fillStyle = '#5c566c';
  for (let x = 0; x < W; x += 12) ctx.fillRect(x, 68, 7, 5);
  ctx.fillStyle = '#3a3448';
  for (let y = 76; y < 94; y += 6) for (let x = (y / 6) % 2 ? 0 : 6; x < W; x += 12) ctx.fillRect(x, y, 1, 5);
  for (let y = 75; y < 94; y += 6) ctx.fillRect(0, y, W, 1);
  ctx.fillStyle = '#7a5a34'; ctx.fillRect(0, 94, W, H - 94);   // sand
  ctx.fillStyle = '#8a6a40';
  for (let y = 95; y < H; y += 2) for (let x = (y % 4) ? 1 : 0; x < W; x += 3) ctx.fillRect(x, y, 1, 1);
  ctx.fillStyle = '#6a4a28';
  for (let i = 0; i < 70; i++) ctx.fillRect(Math.floor(random() * W), 96 + Math.floor(random() * 30), 2, 1);
  ctx.fillStyle = '#6a6070'; ctx.fillRect(4, 84, 26, 10); ctx.fillRect(7, 80, 20, 5);  // leader's rock
  ctx.fillStyle = '#7e7488'; ctx.fillRect(8, 81, 10, 2); ctx.fillRect(5, 85, 6, 2);
  return canvas;
}

function drawTorch(ctx, x, frame) {
  ctx.fillStyle = '#5a3a20'; ctx.fillRect(x, 66, 2, 10);
  const flame = frame % 2 ? ['#ffd040', '#ff8020', '#c02010'] : ['#fff080', '#ffa030', '#e04010'];
  ctx.fillStyle = flame[2]; ctx.fillRect(x - 1, 61, 4, 5);
  ctx.fillStyle = flame[1]; ctx.fillRect(x, 60 + (frame % 2), 2, 5);
  ctx.fillStyle = flame[0]; ctx.fillRect(x, 63, 2, 2);
}

function drawDragon(ctx, x, y, frame, hit, defeated) {
  const body = defeated ? '#6a6a70' : hit ? '#ff6060' : '#b02020', dark = defeated ? '#4a4a50' : '#701010';
  const belly = defeated ? '#8a8a90' : '#e0a040', px = (dx, dy, w, h, c) => { ctx.fillStyle = c; ctx.fillRect(x + dx, y + dy, w, h); };
  const wingUp = !defeated && frame % 8 < 4;
  // wing
  for (let i = 0; i < 16; i++) px(10 + i, (wingUp ? -14 : -8) + Math.floor(i * (wingUp ? 0.9 : 0.5)), 1, 16 - Math.floor(i * (wingUp ? 0.9 : 0.5)), i % 4 ? dark : OUTLINE);
  // tail
  for (let i = 0; i < 14; i++) px(30 + i, 6 - Math.round(4 * Math.sin(i / 4 + frame / 3)), 2, 3, i === 13 ? OUTLINE : body);
  // body and belly
  for (let dy = -6; dy <= 6; dy++) {
    const half = Math.round(15 * Math.sqrt(1 - (dy / 7) ** 2));
    px(20 - half, dy + 4, half * 2, 1, dy > 2 ? belly : body);
  }
  px(5, 0, 2, 12, OUTLINE);
  // legs
  px(10, 10, 4, 6, dark); px(24, 10, 4, 6, dark); px(8, 15, 7, 1, OUTLINE); px(22, 15, 7, 1, OUTLINE);
  // neck and head, facing left
  px(2, -4, 6, 8, body); px(-8, -10, 12, 8, body); px(-12, -6, 6, 4, body);
  px(-12, -3, 8, 1, defeated ? '#4a4a50' : '#f0e0c0');   // teeth
  px(-6, -14, 2, 4, '#f0e0c0'); px(-1, -14, 2, 4, '#f0e0c0');   // horns
  if (defeated) { px(-5, -8, 1, 1, OUTLINE); px(-3, -8, 1, 1, OUTLINE); px(-4, -7, 1, 1, OUTLINE); px(-5, -6, 1, 1, OUTLINE); px(-3, -6, 1, 1, OUTLINE); }
  else { px(-5, -8, 2, 2, '#ffe040'); px(-4, -8, 1, 1, OUTLINE); }
  px(-12, -6, 1, 1, OUTLINE);
}

const shortName = name => String(name || '').replace(/^agent-/, 'a');
const signed = (v, d = 1) => Number.isFinite(v) ? `${v >= 0 ? '+' : ''}${v.toFixed(d)}` : '—';
const clock = seconds => `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;

class Scene {
  constructor(key, onSelect) {
    this.key = key; this.onSelect = onSelect; this.frame = 0; this.seen = new Set(); this.primed = false;
    this.effects = []; this.queue = []; this.anim = new Map(); this.data = null; this.hitFlash = 0; this.breath = null;
    this.root = document.createElement('div'); this.root.className = 'arena8';
    this.hud = document.createElement('div'); this.hud.className = 'arena8-hud';
    this.stage = document.createElement('div'); this.stage.className = 'arena8-stage';
    this.canvas = document.createElement('canvas'); this.canvas.width = W; this.canvas.height = H;
    this.canvas.setAttribute('role', 'img');
    this.overlay = document.createElement('div'); this.overlay.className = 'arena8-overlay';
    this.labels = document.createElement('div'); this.floats = document.createElement('div');
    this.overlay.append(this.labels, this.floats); this.labelSignature = '';
    this.log = document.createElement('div'); this.log.className = 'arena8-log'; this.log.setAttribute('aria-live', 'polite');
    this.stage.append(this.canvas, this.overlay); this.root.append(this.hud, this.stage, this.log);
    this.ctx = this.canvas.getContext('2d'); this.bg = background();
    this.canvas.addEventListener('click', event => {
      const box = this.canvas.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * W;
      const nearest = this.positions().reduce((best, p) => Math.abs(p.x + 6 - x) < Math.abs((best?.x ?? 1e9) + 6 - x) ? p : best, null);
      if (nearest) this.onSelect?.(nearest.agent.search);
    });
  }

  positions() {
    const agents = this.data?.agents || [], n = agents.length, rows = n > 8 ? 2 : 1, perRow = Math.ceil(n / rows);
    const left = 44, right = 222, step = perRow > 1 ? (right - left) / (perRow - 1) : 0;
    return agents.map((agent, i) => {
      const row = rows === 2 ? i % 2 : 0, column = rows === 2 ? Math.floor(i / 2) : i;
      return {agent, x: Math.round(left + column * step + (row ? step / 2 : 0)), y: (row ? GROUND - 12 : GROUND) - 14, row};
    });
  }

  update(data) {
    const previous = new Map((this.data?.agents || []).map(a => [a.search, a.state]));
    this.data = data;
    const palette = PALETTES[data.class] || DEFAULT_PALETTE;
    this.palette = palette;
    this.canvas.setAttribute('aria-label', `${data.build} arena: ${data.agents.length} agents fighting the boss`);
    const events = data.events || [];
    for (const event of events) {
      const id = `${event.kind}|${event.at}|${event.agent}`;
      if (this.seen.has(id)) continue;
      this.seen.add(id);
      if (this.primed && data.live) this.queue.push(event);
    }
    if (!this.primed) {
      for (const agent of data.agents) if (agent.state === 'Eliminated') this.anim.set(agent.search, {dead: 999});
      this.primed = true;
    } else {
      for (const agent of data.agents) if (agent.state === 'Eliminated' && previous.get(agent.search) !== 'Eliminated'
          && !this.queue.some(e => e.kind === 'agent_eliminated' && e.agent === agent.search) && !this.anim.get(agent.search)?.dead)
        this.queue.push({kind: 'agent_eliminated', agent: agent.search});
    }
    // Spread a refresh's events over the next three seconds.
    this.queue.forEach((event, i) => { event.delay ??= Math.round(i * FPS * 3 / Math.max(1, this.queue.length)); });
    this.renderHud(); this.renderLog();
  }

  renderHud() {
    const d = this.data, survivors = d.arena?.elimination?.survivors, total = d.agents.length;
    const best = Math.max(...d.agents.filter(a => a.state !== 'Eliminated').map(a => a.gain).filter(Number.isFinite), -Infinity);
    const confirmed = d.winner ? `Confirmed ${signed(d.winner.paired_gain, 2)} ± ${(d.winner.paired_standard_error ?? 0).toFixed(2)} DPS` : '';
    this.hud.replaceChildren();
    const add = (text, cls) => { const span = document.createElement('span'); span.textContent = text; if (cls) span.className = cls; this.hud.append(span); return span; };
    add(`⚔ ${String(d.build || '').replaceAll('_', ' ').toUpperCase()}${d.round ? ` · ROUND ${d.round}` : ''}${d.race ? ` · ${d.race}` : ''}`, 'title');
    add(`Baseline ${Number.isFinite(d.baseline_dps) ? d.baseline_dps.toFixed(1) : '—'} DPS · best search ${Number.isFinite(best) ? signed(best, 2) : '—'}`);
    if (confirmed) add(confirmed, 'confirmed');
    if (d.arena?.elimination) {
      this.countdown = add('', 'skull');
      add(`Survivors ${survivors ?? total}/${total}`);
    } else this.countdown = null;
  }

  renderLog() {
    const lines = (this.data.events || []).slice(-9).map(event => {
      const line = document.createElement('div');
      const who = `[${event.agent || 'Warchief'}]`;
      switch (event.kind) {
        case 'candidate_result':
          line.className = event.eligible === false ? 'resist' : event.gain > 0 ? 'hit' : 'miss';
          line.textContent = `${who} hits the boss for ${Math.round(event.dps ?? 0).toLocaleString()} DPS (${signed(event.gain, 2)} ± ${(event.se ?? 0).toFixed(2)})${event.eligible === false ? ' — resisted: needs review' : ''}`;
          break;
        case 'agent_theory': line.className = 'say'; line.textContent = `${who} says: ${event.text}`; break;
        case 'leader_nudge': line.className = 'whisper'; line.textContent = `[Warchief] whispers to ${event.agent}: ${event.text}`; break;
        case 'leader_report': line.className = 'yell'; line.textContent = `[Warchief] yells: ${event.text}`; break;
        case 'agent_report': line.className = 'system'; line.textContent = `${who} reports: ${event.text}`; break;
        case 'agent_eliminated': line.className = 'death'; line.textContent = `${event.agent} has been slain by the boss with the lowest DPS (${Math.round(event.dps ?? 0).toLocaleString()}). ${event.survivors ?? ''} remain.`; break;
        case 'search_status': line.className = event.state === 'Finished' ? 'loot' : 'death'; line.textContent = `${event.agent} ${event.state === 'Finished' ? 'leaves the arena victorious' : `is out: ${event.state.toLowerCase()}`}.`; break;
        case 'confirmation_result': line.className = 'system'; line.textContent = `Independent check · ${event.agent}: ${signed(event.gain, 2)} ± ${(event.se ?? 0).toFixed(2)} DPS over ${(event.fights ?? 0).toLocaleString()} fights — ${event.confirmed ? 'CONFIRMED' : 'not confirmed'}`; break;
        default: line.textContent = event.kind;
      }
      return line;
    });
    if (!lines.length) { const idle = document.createElement('div'); idle.className = 'system'; idle.textContent = this.data.live ? 'The arena is quiet…' : 'This round is over.'; lines.push(idle); }
    this.log.replaceChildren(...lines);
  }

  start(event) {
    const spot = this.positions().find(p => p.agent.search === event.agent);
    if (event.kind === 'candidate_result' && spot) {
      const state = this.anim.get(event.agent) || {}; state.lunge = 5; this.anim.set(event.agent, state);
      const colour = this.palette.bolt;
      this.effects.push({type: 'bolt', x: spot.x + 12, y: spot.y + 8, tx: 252, ty: 86, t: 0, n: 6, colour,
        done: () => {
          this.hitFlash = 2;
          const good = event.eligible !== false && event.gain > 0;
          this.float(event.eligible === false ? 'RESIST' : Math.round(event.dps ?? 0).toLocaleString(), 258 + (Math.random() * 30 - 15), 70,
            event.eligible === false ? 'resist' : good ? (event.gain >= (spot.agent.gain ?? 0) - 1e-9 ? 'crit' : 'hit') : 'miss');
        }});
    } else if (event.kind === 'agent_eliminated' && spot) {
      this.breath = {tx: spot.x + 6, ty: spot.y + 8, t: 0, n: 10, agent: event.agent};
      this.float('ELIMINATED', spot.x + 6, spot.y - 10, 'death', 40);
    } else if (event.kind === 'agent_theory' && spot) {
      const state = this.anim.get(event.agent) || {}; state.spoke = FPS * 20; this.anim.set(event.agent, state);
    } else if (event.kind === 'leader_nudge') {
      this.whisper = {agent: event.agent, text: event.text, until: this.frame + FPS * 45};
      const state = this.anim.get(event.agent) || {}; state.whispered = FPS * 45; this.anim.set(event.agent, state);
    } else if (event.kind === 'search_status' && spot && event.state === 'Finished') {
      this.float('VICTORY', spot.x + 6, spot.y - 10, 'loot', 30);
    } else if (event.kind === 'confirmation_result' && spot) {
      this.float(event.confirmed ? 'CONFIRMED' : 'NOT CONFIRMED', spot.x + 6, spot.y - 12, event.confirmed ? 'loot' : 'miss', 30);
    }
  }

  float(text, x, y, cls, life = 18) { this.effects.push({type: 'text', text, x, y, cls, t: 0, n: life}); }

  tick() {
    if (!this.data) return;
    this.frame++;
    for (const event of this.queue) if (event.delay-- <= 0) { event.started = true; this.start(event); }
    this.queue = this.queue.filter(e => !e.started);
    const ctx = this.ctx, d = this.data;
    ctx.drawImage(this.bg, 0, 0);
    drawTorch(ctx, 36, this.frame >> 1); drawTorch(ctx, 236, (this.frame >> 1) + 1);
    const defeated = Boolean(d.winner && d.winner.confirmed_improvement);
    drawDragon(ctx, 262, 92, this.frame, this.hitFlash-- > 0, defeated);
    // boss nameplate bar
    ctx.fillStyle = OUTLINE; ctx.fillRect(244, 58, 58, 4);
    ctx.fillStyle = '#3a1010'; ctx.fillRect(245, 59, 56, 2);
    if (!defeated) { ctx.fillStyle = '#c02020'; ctx.fillRect(245, 59, 56, 2); }
    if (d.leader) {
      const bob = (this.frame >> 2) % 2;
      sprite(ctx, LEADER, 9, 64 + bob, LEADER_COLOURS);
    }
    const spots = this.positions(), maxGain = Math.max(1, ...d.agents.map(a => a.gain).filter(v => Number.isFinite(v) && v > 0));
    const working = d.agents.filter(a => a.state === 'Working');
    const lowest = d.arena?.elimination && working.length > 1 ? working.reduce((a, b) => (b.best_dps < a.best_dps ? b : a)) : null;
    const due = d.arena?.elimination?.next_at ? (Date.parse(d.arena.elimination.next_at) - Date.now()) / 1000 : null;
    for (const spot of spots.sort((a, b) => a.row === b.row ? 0 : a.row ? -1 : 1)) {
      const {agent, x, y} = spot, state = this.anim.get(agent.search) || {};
      if (agent.state === 'Eliminated' && state.dead === undefined && !this.breath) state.dead = 999;
      if (state.dead !== undefined) {
        state.dead++;
        if (state.dead < 14) {                     // falling and burning
          ctx.save(); ctx.translate(x + 7, y + 13); ctx.rotate(Math.min(1, state.dead / 8) * Math.PI / 2);
          sprite(ctx, BODY, -7, -13, heroColours(this.palette, state.dead % 2 ? '#ff5020' : '#401010')); ctx.restore();
        } else {
          sprite(ctx, TOMB, x + 1, y + 5, {k: '#2a2a30', g: '#8b8b95'});
          sprite(ctx, SKULL, x + 10, y + 9, {k: OUTLINE, w: '#e8e4d8', r: '#d02020'});
          ctx.fillStyle = '#e8e4d8'; ctx.fillRect(x - 2, y + 13, 3, 1); ctx.fillRect(x + 12, y + 14, 1, 1);
        }
        this.anim.set(agent.search, state); continue;
      }
      let frame = BODY, dx = 0, dy = (this.frame + x) % 12 < 6 ? 0 : 1;
      if (agent.state === 'Finished') { frame = CHEER; dy = (this.frame >> 1) % 4 === 0 ? -1 : 0; }
      else if (state.lunge > 0) { frame = ATTACK; dx = 3; state.lunge--; }
      else if (agent.state !== 'Working') dy = 0;
      const danger = lowest && lowest.search === agent.search, panic = danger && due !== null && due < 60;
      if (panic) dx += this.frame % 2 ? 1 : -1;
      ctx.globalAlpha = ['Queued', 'Launched'].includes(agent.state) ? 0.45 : 1;
      sprite(ctx, frame, x + dx, y + dy, heroColours(this.palette, danger && this.frame % 6 < 2 ? '#ff7070' : null));
      ctx.globalAlpha = 1;
      if (agent.state === 'Finished') { ctx.fillStyle = '#6a4a28'; ctx.fillRect(x + 13, y - 2, 1, 9); ctx.fillStyle = '#40d040'; ctx.fillRect(x + 14, y - 2, 4, 3); }
      // nameplate bar: share of the best gain in this round
      const fill = Number.isFinite(agent.gain) && agent.gain > 0 ? Math.max(1, Math.round(12 * agent.gain / maxGain)) : 0;
      ctx.fillStyle = OUTLINE; ctx.fillRect(x - 1, y - 4, 14, 3);
      ctx.fillStyle = '#303030'; ctx.fillRect(x, y - 3, 12, 1);
      ctx.fillStyle = agent.state === 'Finished' ? '#40d040' : danger ? '#e03030' : '#30b030'; ctx.fillRect(x, y - 3, fill, 1);
      for (const key of ['spoke', 'whispered']) if (state[key] > 0) state[key]--;
      this.anim.set(agent.search, state);
    }
    if (this.breath) {                             // the boss burns the eliminated agent
      const b = this.breath, f = b.t / b.n;
      for (let i = 0; i < 18; i++) {
        const p = Math.min(1, f + i / 40), fx = 250 + (b.tx - 250) * p + Math.sin(i * 7 + this.frame) * 3, fy = 84 + (b.ty - 84) * p + Math.cos(i * 5 + this.frame) * 3;
        ctx.fillStyle = ['#fff080', '#ffb020', '#ff5010', '#c01010'][i % 4]; ctx.fillRect(Math.round(fx), Math.round(fy), 2, 2);
      }
      if (++b.t > b.n) { const state = this.anim.get(b.agent) || {}; state.dead = 0; this.anim.set(b.agent, state); this.breath = null; }
    }
    for (const effect of this.effects) {
      effect.t++;
      if (effect.type === 'bolt') {
        const p = effect.t / effect.n, bx = Math.round(effect.x + (effect.tx - effect.x) * p), by = Math.round(effect.y + (effect.ty - effect.y) * p - Math.sin(p * Math.PI) * 6);
        ctx.fillStyle = effect.colour; ctx.fillRect(bx, by, 3, 2); ctx.fillStyle = '#ffffff'; ctx.fillRect(bx + 1, by, 1, 1);
        if (effect.t === effect.n) effect.done();
      }
    }
    this.effects = this.effects.filter(e => e.t < e.n || (e.type === 'text' && e.t < e.n));
    this.renderOverlay(spots, lowest, due);
    if (this.countdown) {
      this.countdown.textContent = !d.live ? '☠ the arena is closed' : due === null ? '☠ elimination: waiting for agents' : due > 0 ? `☠ next elimination ${clock(due)}` : '☠ elimination due';
      this.countdown.classList.toggle('urgent', due !== null && due < 60);
    }
  }

  renderOverlay(spots, lowest, due) {
    // Labels and bubbles are rebuilt only when they change, so clicks and animations survive; combat text moves every frame.
    const d = this.data, items = [], pct = (x, y) => `left:${(x / W * 100).toFixed(2)}%;top:${(y / H * 100).toFixed(2)}%`;
    const add = (cls, x, y, text, title, agent) => { const item = {cls, x, y, text, title, agent}; items.push(item); return item; };
    const recent = [...d.agents].filter(a => a.theory?.text && a.state !== 'Eliminated')
      .sort((a, b) => String(b.theory.recorded_at).localeCompare(String(a.theory.recorded_at)));
    const speaking = new Set(recent.slice(0, d.agents.length > 8 ? 3 : 4).map(a => a.search));
    for (const spot of spots) {
      const {agent, x, y, row} = spot, state = this.anim.get(agent.search) || {};
      const dead = agent.state === 'Eliminated';
      const label = dead ? `${shortName(agent.search)} ✝` : `${shortName(agent.search)} ${signed(agent.gain)}`;
      add(`arena8-name${dead ? ' dead' : agent.state === 'Finished' ? ' done' : ''}`, x + 6, y - 9, label,
        `${agent.search} · ${agent.state} · ${agent.evaluations ?? 0} scored · best ${agent.best_dps ?? '—'} DPS${agent.style ? ` · prompt style ${agent.style}` : ''}`, agent.search);
      if (lowest?.search === agent.search) add(`arena8-mark danger${due !== null && due < 60 ? ' urgent' : ''}`, x + 6, y - 15, '!', 'Lowest DPS: next to be eliminated');
      if (state.whispered > 0 && !dead) add('arena8-mark whisper', x + 12, y - 14, '✉', 'The Warchief just whispered to this agent');
      if (!dead && (speaking.has(agent.search) || state.spoke > 0) && agent.theory?.text) {
        const text = agent.theory.text.length > 90 ? agent.theory.text.slice(0, 88) + '…' : agent.theory.text;
        add(`arena8-bubble${row ? ' back' : ''}${state.spoke > 0 ? ' fresh' : ''}`, x + 6, (spots.indexOf(spot) % 2 ? 10 : 30) + (row ? -6 : 0), text, agent.theory.text, agent.search);
      }
    }
    if (d.leader) {
      const w = this.whisper && this.whisper.until > this.frame ? this.whisper : null;
      const last = (d.arena?.nudges || []).at(-1);
      const report = (d.arena?.leader_reports || []).at(-1);
      const text = w ? `${w.agent}! ${w.text}` : !d.live ? (report ? report.message : 'The arena is closed.')
        : !d.leader.prompts_submitted && d.leader.assigned ? 'Silence! I am writing your orders…'
        : last ? `${last.agent}! ${last.message}` : d.leader.assigned ? 'Fight, worms! The weakest will burn.' : 'The Warchief has not arrived.';
      add(`arena8-bubble leader${w ? ' fresh' : ''}`, 30, 6, text.length > 120 ? text.slice(0, 118) + '…' : text, text);
      add('arena8-name leader', 16, 58, 'Warchief', 'Round leader: writes the prompts and whispers to the agents');
    }
    add('arena8-name boss', 272, 52, 'Dragonkin Boss', 'The reference boss every build is simulated against');
    const signature = JSON.stringify(items);
    if (signature !== this.labelSignature) {
      this.labelSignature = signature;
      this.labels.replaceChildren(...items.map(item => {
        const node = document.createElement('div'); node.className = item.cls; node.style.cssText = pct(item.x, item.y); node.textContent = item.text;
        if (item.title) node.title = item.title;
        if (item.agent) node.addEventListener('click', () => this.onSelect?.(item.agent));
        return node;
      }));
    }
    this.floats.replaceChildren(...this.effects.filter(e => e.type === 'text').map(effect => {
      const node = document.createElement('div'); node.className = `arena8-float ${effect.cls}`;
      node.style.cssText = `${pct(effect.x, effect.y - effect.t * 1.2)};opacity:${Math.max(0, 1 - effect.t / effect.n)}`;
      node.textContent = effect.text; return node;
    }));
  }
}

export class ArenaScenes {
  constructor(onSelect) {
    this.scenes = new Map(); this.onSelect = onSelect; this.last = 0;
    const loop = time => {
      if (time - this.last >= 1000 / FPS) {
        this.last = time;
        for (const scene of this.scenes.values()) if (scene.root.isConnected) scene.tick();
      }
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  mount(key, data) {
    let scene = this.scenes.get(key);
    if (!scene) { scene = new Scene(key, agent => this.onSelect?.(key, agent)); this.scenes.set(key, scene); }
    scene.update(data);
    return scene.root;
  }

  prune(keys) {
    for (const key of this.scenes.keys()) if (!keys.has(key)) this.scenes.delete(key);
  }
}
