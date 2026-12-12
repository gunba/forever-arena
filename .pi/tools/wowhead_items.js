// Refreshes the arena's view of new Forever items from Wowhead: list rows (stats) for rare and epic items by item id
// range, the loot lists of the open raids' creatures (which give the drop sources), and the tooltips of the items
// upstream's database lacks, into ~/.cache/forever-arena/wowhead/; then runs tools/wowhead-items.py and tools/build.sh.
// Every page is fetched inside one Chrome tab on wowhead.com (opened and closed through the CDP endpoint at
// 127.0.0.1:9222), one at a time: Wowhead's www host refuses the browser for a while after bursts, and tabs that
// navigate between Wowhead pages have been lost mid-run. Commit engine/items/wowhead.json afterwards.
// rows: false skips the item lists (their pages fill the list from a script, so the page text carries no rows; the
// old navigate-based run read them from the rendered page) and keeps the saved rows.json.
// args: {"from": 270000, "to": 310000, "step": 4000, "zones": [16597, 16871, 2159], "npcs": [10184], "rows": false, "build": true}
const from = args.from ?? 270000, to = args.to ?? 310000, step = args.step ?? 4000;
const zones = args.zones ?? [16597, 16871, 2159], extraNpcs = args.npcs ?? [10184];
const cache = '/home/jordan/.cache/forever-arena/wowhead';
const value = (e) => { const o = typeof e === 'string' ? JSON.parse(e) : e; const v = o.result ? o.result.value : o; return typeof v === 'string' ? JSON.parse(v) : v; };
// Runs an async page script that stores its result in window.__job, polling until it finishes.
async function job(tab, body, what, seconds) {
  await tools.chrome_devtools_evaluate({pageId: tab, expression: 'window.__job=null;(async()=>{try{window.__job={ok:await (async()=>{' + body + '})()}}catch(err){window.__job={err:String(err)}}})();1', description: 'Start ' + what});
  for (let waited = 0; waited < seconds; waited += 10) {
    await tools.bash({command: 'sleep 10', description: 'Wait for ' + what});
    const r = value(await tools.chrome_devtools_evaluate({pageId: tab, expression: 'JSON.stringify(window.__job)', description: 'Check ' + what}));
    if (r) { if (r.err) throw new Error(what + ': ' + r.err); return r.ok; }
  }
  throw new Error(what + ' did not finish in ' + seconds + ' s');
}
// Page helpers: the www host's pages embed each list as a Listview whose data array follows its id.
const helpers = "const sleep=ms=>new Promise(r=>setTimeout(r,ms));const get=async u=>{for(let i=0;i<4;i++){const r=await fetch(u);if(r.ok)return r.text();await sleep(15000)}throw new Error('Wowhead refused '+u)};const listData=(t,id)=>{const i=t.indexOf(\"id: '\"+id+\"'\");if(i<0)return null;const m=/data: ?\\[/.exec(t.slice(i));if(!m)return null;const s=i+m.index+m[0].length-1;let d=0,j=s;for(;j<t.length;j++){const c=t[j];if(c==='[')d++;else if(c===']'){if(--d===0)break}else if(c==='\"'){j++;while(t[j]!=='\"'){if(t[j]==='\\\\')j++;j++}}}return JSON.parse(t.slice(s,j+1))};";
const opened = await tools.bash({command: 'curl -s -X PUT "http://127.0.0.1:9222/json/new?https://www.wowhead.com/forever/"', description: 'Open a tab on Wowhead'});
const tab = JSON.parse(opened.output).id;
await tools.bash({command: 'sleep 8', description: 'Wait for Wowhead to load'});
let rowsCount = 0;
try {
  if (args.rows === true) {
    const ranges = [];
    for (const q of [4, 3]) for (let a = from; a < to; a += step) ranges.push([q, a, a + step]);
    const rows = await job(tab, helpers + "const out=[];for(const [q,a,b] of " + JSON.stringify(ranges) + "){const d=listData(await get('https://www.wowhead.com/forever/items/quality:'+q+'?filter=151:151;2:5;'+a+':'+b),'items')||[];if(d.length>=1000)throw new Error('range '+a+'-'+b+' fills a page; use a smaller step');out.push(...d.map(x=>Object.fromEntries(Object.entries(x).filter(([k])=>!k.startsWith('__')))));await sleep(1500)}return JSON.stringify(out)", 'the item lists', 600);
    await tools.write({path: cache + '/rows.json', content: rows, description: 'Save the list rows'});
    rowsCount = JSON.parse(rows).length;
  }
  // A zone page lists the zone's loot, each item with the creatures that drop it (sourcemore), so three pages give
  // every raid's drops; a creature page each would trip Wowhead's refusals.
  const loot = await job(tab, helpers + "const npcs={},drops={};for(const z of " + JSON.stringify(zones) + "){for(const x of listData(await get('https://www.wowhead.com/forever/zone='+z),'drops')||[]){for(const s of x.sourcemore||[]){if(s.t!==1||!s.ti)continue;npcs[s.ti]=npcs[s.ti]||{name:s.n,zone:s.z||z};(drops[s.ti]=drops[s.ti]||[]).push([x.id,x.name,x.level,x.quality,x.slot,x.classs,x.subclass])}}await sleep(3000)}for(const id of " + JSON.stringify(extraNpcs) + "){if(drops[id])continue;npcs[id]={name:'npc '+id,zone:" + zones[zones.length - 1] + "};drops[id]=(listData(await get('https://www.wowhead.com/forever/npc='+id),'drops')||[]).map(x=>[x.id,x.name,x.level,x.quality,x.slot,x.classs,x.subclass])}return JSON.stringify({npcs,drops})", 'the loot lists', 600);
  await tools.write({path: cache + '/npc-drops.json', content: loot, description: 'Save the loot lists'});
  const missing = await tools.bash({command: "cd ~/Desktop/Projects/forever-arena && python3 -c \"import json;rows=json.load(open('" + cache + "/rows.json'));loot=json.load(open('" + cache + "/npc-drops.json'))['drops'];known={i['id'] for i in json.load(open('upstream/assets/database/db.json'))['items']};ids={r['id'] for r in rows if r.get('slot',0)>0 and r.get('level',0)>=60}|{d[0] for v in loot.values() for d in v if (d[4] or 0)>0 and (d[2] or 0)>=60 and (d[3] or 0)>=3};print(json.dumps(sorted(ids-known)))\"", description: 'List the items upstream lacks'});
  const ids = JSON.parse(missing.output);
  // Tooltips come from Wowhead's tooltip service, which the www host's refusals do not reach.
  const tips = await job(tab, "const out={};for(const i of " + JSON.stringify(ids) + "){try{out[i]=(await fetch('https://nether.wowhead.com/forever/tooltip/item/'+i).then(r=>r.json())).tooltip||null}catch(err){out[i]=null}await new Promise(r=>setTimeout(r,250))}return JSON.stringify(out)", 'the tooltips', 600);
  await tools.write({path: cache + '/tooltips.json', content: tips, description: 'Save the tooltips'});
} finally {
  await tools.bash({command: 'curl -s "http://127.0.0.1:9222/json/close/' + tab + '"', description: 'Close the Wowhead tab'});
}
const convert = await tools.bash({command: 'cd ~/Desktop/Projects/forever-arena && python3 tools/wowhead-items.py' + (args.build === false ? '' : ' && tools/build.sh | tail -1'), description: 'Convert the records and rebuild', wait: 60});
return {rows: rowsCount, report: convert.output};
