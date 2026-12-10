// Refreshes the arena's extra items from Wowhead: collects Wowhead's list rows (stats) for new Forever rare and
// epic items by item id range, and the tooltips (effects, sets) of those upstream's database lacks, into
// ~/.cache/forever-arena/wowhead/, then runs tools/wowhead-items.py and tools/build.sh. Uses its own Chrome tab
// (opened and closed through the CDP endpoint at 127.0.0.1:9222). Commit engine/items/wowhead.json afterwards.
// args: {"from": 270000, "to": 300000, "step": 4000, "build": true}
const from = args.from ?? 270000, to = args.to ?? 300000, step = args.step ?? 4000;
const cache = '/home/jordan/.cache/forever-arena/wowhead';
const opened = await tools.bash({command: 'curl -s -X PUT "http://127.0.0.1:9222/json/new?about:blank"', description: 'Open a tab for Wowhead'});
const tab = JSON.parse(opened.output).id;
const rows = [];
try {
  for (const quality of ['quality:4', 'quality:3']) {
    for (let a = from; a < to; a += step) {
      await tools.chrome_devtools_navigate({pageId: tab, url: 'https://www.wowhead.com/forever/items/' + quality + '?filter=151:151;2:5;' + a + ':' + (a + step), description: 'List Wowhead items ' + a + '-' + (a + step)});
      await tools.bash({command: 'sleep 6', description: 'Wait for the list to load'});
      const e = await tools.chrome_devtools_evaluate({pageId: tab, expression: "JSON.stringify(((window.g_listviews||{}).items||{data:[]}).data.map(x=>Object.fromEntries(Object.entries(x).filter(([k])=>!k.startsWith('__')))))", description: 'Read the list rows'});
      const page = JSON.parse(JSON.parse(e).result.value);
      // Wowhead lists at most 1,000 rows a page; a full page means the range must be split.
      if (page.length >= 1000) throw new Error('range ' + a + '-' + (a + step) + ' fills a page; use a smaller step');
      rows.push(...page);
    }
  }
  await tools.write({path: cache + '/rows.json', content: JSON.stringify(rows), description: 'Save the list rows'});
  const missing = await tools.bash({command: "cd ~/Desktop/Projects/forever-arena && python3 -c \"import json;rows=json.load(open('" + cache + "/rows.json'));known={i['id'] for i in json.load(open('upstream/assets/database/db.json'))['items']};print(json.dumps(sorted({r['id'] for r in rows if r['id'] not in known and r.get('slot',0)>0 and r.get('level',0)>=60})))\"", description: 'List the items upstream lacks'});
  const ids = JSON.parse(missing.output);
  const tips = {};
  for (let i = 0; i < ids.length; i += 25) {
    const batch = ids.slice(i, i + 25);
    const e = await tools.chrome_devtools_evaluate({pageId: tab, awaitPromise: true, expression: 'Promise.all(' + JSON.stringify(batch) + ".map(i=>fetch('https://nether.wowhead.com/forever/tooltip/item/'+i).then(r=>r.json()).then(j=>[i,j.tooltip]).catch(()=>[i,null]))).then(x=>JSON.stringify(x))", description: 'Fetch tooltips'});
    for (const [id, tip] of JSON.parse(JSON.parse(e).result.value)) tips[id] = tip;
  }
  await tools.write({path: cache + '/tooltips.json', content: JSON.stringify(tips), description: 'Save the tooltips'});
} finally {
  await tools.bash({command: 'curl -s "http://127.0.0.1:9222/json/close/' + tab + '"', description: 'Close the Wowhead tab'});
}
const convert = await tools.bash({command: 'cd ~/Desktop/Projects/forever-arena && python3 tools/wowhead-items.py' + (args.build === false ? '' : ' && tools/build.sh | tail -1'), description: 'Convert the records and rebuild', wait: 60});
return {rows: rows.length, report: convert.output};
