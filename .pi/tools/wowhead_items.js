// Refreshes the arena's extra items from Wowhead: collects Wowhead's list rows (stats) for new Forever rare and
// epic items by item id range, the loot lists of the open raids' creatures, and the tooltips (effects, sets) of the
// items upstream's database lacks, into ~/.cache/forever-arena/wowhead/, then runs tools/wowhead-items.py and
// tools/build.sh. Raid loot that reuses classic item ids (Vis'kag, Eskhandar's pieces) has no list row in the id
// range and is read from its tooltip. Uses its own Chrome tab (opened and closed through the CDP endpoint at
// 127.0.0.1:9222). Wowhead's www host refuses the browser for a while after bursts of requests, so pages are read one
// at a time. Commit engine/items/wowhead.json afterwards.
// args: {"from": 270000, "to": 310000, "step": 4000, "zones": [16597, 16871, 2159], "npcs": [10184], "build": true}
const from = args.from ?? 270000, to = args.to ?? 310000, step = args.step ?? 4000;
const zones = args.zones ?? [16597, 16871, 2159], extraNpcs = args.npcs ?? [10184];
const cache = '/home/jordan/.cache/forever-arena/wowhead';
const value = (e) => { const o = typeof e === 'string' ? JSON.parse(e) : e; const v = o.result ? o.result.value : o; return typeof v === 'string' ? JSON.parse(v) : v; };
const opened = await tools.bash({command: 'curl -s -X PUT "http://127.0.0.1:9222/json/new?about:blank"', description: 'Open a tab for Wowhead'});
const tab = JSON.parse(opened.output).id;
const rows = [];
try {
  for (const quality of ['quality:4', 'quality:3']) {
    for (let a = from; a < to; a += step) {
      await tools.chrome_devtools_navigate({pageId: tab, url: 'https://www.wowhead.com/forever/items/' + quality + '?filter=151:151;2:5;' + a + ':' + (a + step), description: 'List Wowhead items ' + a + '-' + (a + step)});
      await tools.bash({command: 'sleep 6', description: 'Wait for the list to load'});
      const page = value(await tools.chrome_devtools_evaluate({pageId: tab, expression: "JSON.stringify({title: document.title, rows: ((window.g_listviews||{}).items||{data:[]}).data.map(x=>Object.fromEntries(Object.entries(x).filter(([k])=>!k.startsWith('__'))))})", description: 'Read the list rows'}));
      if (page.title.startsWith('ERROR')) throw new Error('Wowhead refused the list page; wait and run again');
      // Wowhead lists at most 1,000 rows a page; a full page means the range must be split.
      if (page.rows.length >= 1000) throw new Error('range ' + a + '-' + (a + step) + ' fills a page; use a smaller step');
      rows.push(...page.rows);
    }
  }
  await tools.write({path: cache + '/rows.json', content: JSON.stringify(rows), description: 'Save the list rows'});
  const npcs = {};
  for (const z of zones) {
    await tools.chrome_devtools_navigate({pageId: tab, url: 'https://www.wowhead.com/forever/zone=' + z, description: 'Open the raid zone ' + z});
    await tools.bash({command: 'sleep 6', description: 'Wait for the zone page'});
    for (const [id, name] of value(await tools.chrome_devtools_evaluate({pageId: tab, expression: "JSON.stringify(g_listviews.npcs ? g_listviews.npcs.data.map(x => [x.id, x.name]) : [])", description: 'Read the zone creatures'}))) npcs[id] = {name, zone: z};
  }
  for (const id of extraNpcs) npcs[id] = npcs[id] ?? {name: 'npc ' + id, zone: zones[zones.length - 1]};
  // Each creature page embeds its loot list as a Listview's data array; read them in the page, one a second.
  const lootScript = "window.__loot={};(async()=>{for(const id of IDS){try{const t=await fetch('https://www.wowhead.com/forever/npc='+id).then(r=>r.text());const i=t.indexOf(\"id: 'drops'\");if(i<0){window.__loot[id]=[];continue}const s=t.indexOf('data:[',i)+5;let d=0,j=s;for(;j<t.length;j++){const c=t[j];if(c==='[')d++;else if(c===']'){if(--d===0)break}else if(c==='\"'){j++;while(t[j]!=='\"'){if(t[j]==='\\\\')j++;j++}}}window.__loot[id]=JSON.parse(t.slice(s,j+1)).map(x=>[x.id,x.name,x.level,x.quality,x.slot,x.classs,x.subclass])}catch(err){window.__loot[id]='ERR '+err}await new Promise(r=>setTimeout(r,1000))}window.__lootDone=true})();'started'";
  await tools.chrome_devtools_evaluate({pageId: tab, expression: lootScript.replace('IDS', JSON.stringify(Object.keys(npcs))), description: 'Read the creatures loot lists in the page'});
  await tools.bash({command: 'sleep ' + (Object.keys(npcs).length * 1.5 + 10), description: 'Wait for the loot lists'});
  const drops = value(await tools.chrome_devtools_evaluate({pageId: tab, expression: "JSON.stringify(window.__lootDone ? window.__loot : null)", description: 'Collect the loot lists'}));
  if (!drops) throw new Error('loot lists did not finish');
  const failed = Object.entries(drops).filter(([, v]) => typeof v === 'string');
  if (failed.length) throw new Error('loot lists failed: ' + failed.map(([k, v]) => k + ' ' + v).join('; ').slice(0, 300));
  await tools.write({path: cache + '/npc-drops.json', content: JSON.stringify({npcs, drops}), description: 'Save the loot lists'});
  const missing = await tools.bash({command: "cd ~/Desktop/Projects/forever-arena && python3 -c \"import json;rows=json.load(open('" + cache + "/rows.json'));loot=json.load(open('" + cache + "/npc-drops.json'))['drops'];known={i['id'] for i in json.load(open('upstream/assets/database/db.json'))['items']};ids={r['id'] for r in rows if r.get('slot',0)>0 and r.get('level',0)>=60}|{d[0] for v in loot.values() for d in v if (d[4] or 0)>0 and (d[2] or 0)>=60 and (d[3] or 0)>=3};print(json.dumps(sorted(ids-known)))\"", description: 'List the items upstream lacks'});
  const ids = JSON.parse(missing.output);
  // Tooltips come from Wowhead's tooltip service, which the www host's refusals do not reach.
  await tools.chrome_devtools_evaluate({pageId: tab, expression: "window.__tips={};(async()=>{for(const i of " + JSON.stringify(ids) + "){try{const j=await fetch('https://nether.wowhead.com/forever/tooltip/item/'+i).then(r=>r.json());window.__tips[i]=j.tooltip||null}catch(err){window.__tips[i]=null}await new Promise(r=>setTimeout(r,250))}window.__tipsDone=true})();'started'", description: 'Fetch the tooltips in the page'});
  await tools.bash({command: 'sleep ' + Math.ceil(ids.length * 0.5 + 10), description: 'Wait for the tooltips'});
  const tips = value(await tools.chrome_devtools_evaluate({pageId: tab, expression: "JSON.stringify(window.__tipsDone ? window.__tips : null)", description: 'Collect the tooltips'}));
  if (!tips) throw new Error('tooltips did not finish');
  await tools.write({path: cache + '/tooltips.json', content: JSON.stringify(tips), description: 'Save the tooltips'});
} finally {
  await tools.bash({command: 'curl -s "http://127.0.0.1:9222/json/close/' + tab + '"', description: 'Close the Wowhead tab'});
}
const convert = await tools.bash({command: 'cd ~/Desktop/Projects/forever-arena && python3 tools/wowhead-items.py' + (args.build === false ? '' : ' && tools/build.sh | tail -1'), description: 'Convert the records and rebuild', wait: 60});
return {rows: rows.length, report: convert.output};
