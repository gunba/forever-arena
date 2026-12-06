#!/usr/bin/env python3
"""What a profile's consumables cost per raid at auction prices, and the DPS each one adds.

usage: tools/consume-value.py PROFILE [--snapshot DIR] [--bosses N] [--hours H] [--iterations N]

Each consumable's DPS is the build's single-target DPS (one level-63 target, fights of 120-300 s) minus its
DPS without that consumable, on the same seeds. Units per raid: a buff that lasts 5 minutes or more is applied
before a boss when it has run out, so min(bosses, raid minutes / its duration) of them; anything shorter
(potions, explosives, conjured items) is pressed as often as the rotation presses it in a fight, times the
bosses. Food and weapon stones and oils, whose own spells do not carry the buff's duration, last 15 and 30 minutes. Prices are what a buyer pays on the Horde auction house of a forever-gold snapshot (snapshot.py,
from the Forever AH API): the 10th-percentile listing, else the lowest listing, else the 14-day market value.
Durations come from upstream's spell data."""
import argparse, copy, gzip, json, math, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import gear_moves as G

SPELLS = ROOT / 'upstream/sim/core/spelldata/spells_auto_gen.go'
SNAPSHOTS = Path.home() / '.cache/forever-gold/snapshots'
HORDE = 'house-5.json.gz'  # Forever AH key of the PvP Horde house (Blizzard id 113)
LONG_BUFF_MS = 300_000
# Minutes a buff lasts by upstream's ConsumableType (flask, food, imbue, elixir), for items whose own spell is short
# or states no duration: food's spell is the eating, its Well Fed another spell; weapon stones and oils state none.
TYPE_MINUTES = {2: 120, 3: 15, 6: 30, 11: 60}


def durations(ids):
    """Buff duration in ms by spell id, for the given ids (0 when the data states none)."""
    want, found = {str(i) for i in ids}, {}
    pattern = re.compile(r'^\t\{ID: (\d+), Name: "[^"]*"(.*)')
    with SPELLS.open() as f:
        for line in f:
            m = pattern.match(line)
            if m and m[1] in want:
                d = re.search(r'DurationMs: (-?\d+)', m[2])
                found[int(m[1])] = int(d[1]) if d else 0
    return found


def prices(snapshot):
    data = json.loads(gzip.decompress((snapshot / HORDE).read_bytes()))
    out = {}
    for r in data['rows']:
        c, s = r.get('current') or {}, r.get('stats') or {}
        for key, label in (('p10_unit', 'p10 listing'), ('min_unit', 'lowest listing')):
            if c.get(key):
                out[r['item']['item_id']] = (c[key] / 10_000, label, c.get('quantity') or 0)
                break
        else:
            if s.get('market_value'):
                out[r['item']['item_id']] = (s['market_value'] / 10_000, '14-day value', 0)
    return out, data.get('as_of')


def simulate(request, iterations, threads):
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / 'request.json', Path(tmp) / 'result.json'
        src.write_text(json.dumps(request))
        subprocess.run([str(ROOT / 'build/arena-sim'), 'sim', '--request', str(src), '--output', str(dst),
                        '--threads', str(threads)], check=True, stdout=subprocess.DEVNULL)
        player = json.loads(dst.read_text())['raidMetrics']['parties'][0]['players'][0]
    casts = {}
    for a in player['actions']:
        item = a['id'].get('itemId')
        if item:
            casts[item] = casts.get(item, 0) + sum(t.get('casts', 0) for t in a['targets']) / iterations
    return player['dps']['avg'], player['dps'].get('stdev', 0), casts


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('profile')
    ap.add_argument('--snapshot', type=Path, help='forever-gold snapshot folder (default: the newest)')
    ap.add_argument('--bosses', type=int, default=13)
    ap.add_argument('--hours', type=float, default=3.0)
    ap.add_argument('--iterations', type=int, default=10000)
    ap.add_argument('--threads', type=int, default=20)
    args = ap.parse_args()
    snapshot = args.snapshot or sorted(p for p in SNAPSHOTS.iterdir() if p.is_dir())[-1]
    price, as_of = prices(snapshot)
    db = json.loads(G.DB.read_text())
    cons = {c['id']: c for c in db['consumables']}
    request = copy.deepcopy(json.loads((ROOT / 'profiles' / f'{args.profile}.json').read_text())['request'])
    request['encounter'].update(duration=210, durationVariation=90)
    request['simOptions'] = {'iterations': args.iterations, 'randomSeed': 20261206}
    used = G.player(request)['consumables']
    items = [(k, i) for k, v in used.items() for i in (v if isinstance(v, list) else [v])]
    buff = {i: (cons[i].get('itemEffects') or [{}])[0].get('buffId') for _, i in items}
    length = durations(b for b in buff.values() if b)

    base, sd, casts = simulate(request, args.iterations, args.threads)
    none = copy.deepcopy(request)
    G.player(none)['consumables'] = {}
    bare, _, _ = simulate(none, args.iterations, args.threads)
    se = math.sqrt(2) * sd / math.sqrt(args.iterations)  # bound: ignores the shared seeds' correlation
    rows = []
    for field, item in items:
        variant = copy.deepcopy(request)
        c = G.player(variant)['consumables']
        if isinstance(c[field], list):
            c[field] = [x for x in c[field] if x != item]
        else:
            del c[field]
        dps, _, _ = simulate(variant, args.iterations, args.threads)
        ms = length.get(buff[item], 0)
        if ms < LONG_BUFF_MS:
            ms = TYPE_MINUTES.get(cons[item].get('type'), 0) * 60_000 or ms
        if ms >= LONG_BUFF_MS:
            units = min(args.bosses, math.ceil(args.hours * 3_600_000 / ms))
            how = f'{ms / 60000:g}-min buff'
        else:
            units = casts.get(item, 0) * args.bosses
            how = f'{casts.get(item, 0):.2f} a fight'
        unit, src, listed = price.get(item, (None, 'no auction price', 0))
        gold = unit * units if unit is not None else None
        rows.append({'name': cons[item]['name'], 'dps': base - dps, 'units': units, 'how': how, 'unit': unit,
                     'src': src, 'listed': listed, 'gold': gold})
        print(f"  {cons[item]['name']}: {base - dps:+.1f} DPS", file=sys.stderr, flush=True)
    rows.sort(key=lambda r: -(r['dps'] / r['gold']) if r['gold'] else (0 if r['gold'] is None else -1e9))
    print(f'{args.profile}: {base:.1f} DPS with every consumable, {bare:.1f} with none; one consumable\'s DPS is '
          f'+-{se:.1f} at most (1 SE, {args.iterations} fights of 120-300 s)')
    print(f'Prices: Horde auction house, {snapshot.name} (as of {as_of}). Raid: {args.bosses} bosses in {args.hours:g} hours.')
    print('| Item | DPS | Use | Units/raid | Unit price (g) | Gold/raid | DPS per 10 g |')
    print('|---|---|---|---|---|---|---|')
    for r in rows:
        unit = f"{r['unit']:.2f} ({r['src']}, {r['listed']} listed)" if r['unit'] is not None else r['src']
        gold = f"{r['gold']:.1f}" if r['gold'] is not None else '?'
        per = f"{10 * r['dps'] / r['gold']:.2f}" if r['gold'] else '-'
        print(f"| {r['name']} | {r['dps']:+.1f} | {r['how']} | {r['units']:.1f} | {unit} | {gold} | {per} |")
    total = sum(r['gold'] for r in rows if r['gold'])
    print(f'Total: {total:.0f} gold a raid ({total / args.bosses:.1f} a boss) for the priced items.')


if __name__ == '__main__':
    main()
