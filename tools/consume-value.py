#!/usr/bin/env python3
"""What a profile's consumables cost per raid at auction prices, and the DPS each one adds.

usage: tools/consume-value.py PROFILE [--snapshot DIR] [--bosses N] [--hours H] [--drop ID,...] [--iterations N]
                              [--bank BANK --situation NAME]

Each consumable's DPS is the build's single-target DPS (one level-63 target, fights of 120-300 s) minus its
DPS without that consumable, on the same seeds. With --bank and --situation (a tank), the score is instead the
bank's tps_alive against that situation's target with its healing, on the same fight lengths: the tank's threat
per second, 0 in a fight it dies in, so a defensive consumable's worth is the fights it saves; the table also
gives the share of fights the tank dies in without each consumable. Units per raid: a buff that lasts 5 minutes or more is applied
before a boss when it has run out, so min(bosses, raid minutes / its duration) of them; anything shorter
(potions, explosives, conjured items) is pressed as often as the rotation presses it in a fight, times the
bosses. Food and weapon stones and oils, whose own spells do not carry the buff's duration, last 15 and 30
minutes; other durations come from upstream's spell data.

Prices are what a buyer pays on the Horde auction house: the 10th-percentile listing, else the lowest listing,
else the 14-day market value. An item in TURN_INS costs the cheaper of its own listing and its inputs' price.
Without --snapshot, the prices are fetched item by item from the Forever AH API's search (its whole-house pages
fail often) into ~/.cache/forever-arena/prices/; --snapshot reads such a folder or a forever-gold snapshot.
--drop scores the build without the listed consumable ids together, for a cheaper set."""
import argparse, copy, datetime as dt, gzip, json, math, re, statistics, subprocess, sys, tempfile, time
import urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import gear_moves as G

SPELLS = ROOT / 'upstream/sim/core/spelldata/spells_auto_gen.go'
PRICES = Path.home() / '.cache/forever-arena/prices'
HORDE = 'house-5.json.gz'  # Forever AH key of the PvP Horde house (Blizzard id 113)
API = 'https://forever-ah.com/v1'
USER_AGENT = 'forever-arena/0.1 (consumable costs; one request a second)'
LONG_BUFF_MS = 300_000
# Minutes a buff lasts by upstream's ConsumableType (flask, food, imbue, elixir), for items whose own spell is short
# or states no duration: food's spell is the eating, its Well Fed another spell; weapon stones and oils state none.
TYPE_MINUTES = {2: 120, 3: 15, 6: 30, 11: 60}
# Consumables made from other items (Wowhead Forever, 6 Dec 2026): how, the inputs (id, name, count) and the yield.
TURN_INS = {
    12451: ("Winterfall E'ko turn-in", ((12431, "Winterfall E'ko", 3),), 3),          # Juju Power
    12460: ("Frostmaul E'ko turn-in", ((12436, "Frostmaul E'ko", 3),), 3),            # Juju Might
    8410: ('Rage of Ages turn-in', ((8391, 'Snickerfang Jowl', 3), (8392, 'Blasted Boar Lung', 2),
                                    (8393, 'Scorpok Pincer', 1)), 1),                  # R.O.I.D.S.
    274274: ('Alchemy', ((248822, 'Death Lotus', 1), (248821, 'Demonsage', 18), (13465, 'Mountain Silversage', 6),
                         (18256, 'Imbued Vial', 1)), 1),                               # Flask of Natural Aggression
    11566: ("Un'Goro pylon turn-in", ((11186, 'Red Power Crystal', 10), (11188, 'Yellow Power Crystal', 10)), 6),
}
# Consumables that cost the player who uses them no gold, and why (Wowhead Forever, 9 Dec 2026).
FREE = {9421: 'a warlock in the raid conjures it',                                    # Major Healthstone
        11951: 'binds on pickup: gathered from Corrupted Whipper Roots in Felwood',     # Whipper Root Tuber
        282011: 'binds on pickup; never listed on the auction house'}                   # Restored Healing Potion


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


def fetch(names):
    """Search the API for each (id, name) and write the matching rows as a one-house snapshot folder."""
    rows, as_of = [], None
    for item, name in names.items():
        url = f'{API}/houses/5/market?q={urllib.parse.quote(name)}'
        for attempt in range(5):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': USER_AGENT}),
                                            timeout=60) as r:
                    page = json.loads(r.read())
                break
            except (urllib.error.URLError, TimeoutError) as e:
                print(f'  {name}: {e}, retrying', file=sys.stderr)
                time.sleep(5 * (attempt + 1))
        else:
            sys.exit(f'{name}: the Forever AH API did not answer')
        as_of = page['as_of']
        rows += [r for r in page['rows'] if r['item']['item_id'] == item]
        time.sleep(1.1)
    folder = PRICES / dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%MZ')
    folder.mkdir(parents=True, exist_ok=True)
    (folder / HORDE).write_bytes(gzip.compress(json.dumps({'as_of': as_of, 'rows': rows}).encode()))
    return folder


def listings(snapshot):
    data = json.loads(gzip.decompress((snapshot / HORDE).read_bytes()))
    out = {}
    for r in data['rows']:
        c, s = r.get('current') or {}, r.get('stats') or {}
        for key, label in (('p10_unit', 'p10 listing'), ('min_unit', 'lowest listing')):
            if c.get(key):
                out[r['item']['item_id']] = (c[key] / 10_000, f"{label}, {c.get('quantity') or 0} listed")
                break
        else:
            if s.get('market_value'):
                out[r['item']['item_id']] = (s['market_value'] / 10_000, '14-day value')
    return out, data.get('as_of')


def unit_price(item, listed):
    """(gold, source) for one unit: the cheaper of its listing and its turn-in's inputs, or None."""
    if item in FREE:
        return 0.0, FREE[item]
    best = listed.get(item)
    if item in TURN_INS:
        how, inputs, made = TURN_INS[item]
        if all(i in listed for i, _, _ in inputs):
            gold = sum(listed[i][0] * n for i, _, n in inputs) / made
            parts = ' + '.join(f'{n} {name}' for _, name, n in inputs)
            if best is None or gold < best[0]:
                best = (gold, f'{how}: {parts}' + (f' per {made}' if made > 1 else ''))
    return best


def simulate(request, iterations, threads, situation=None):
    """(score, its standard deviation per fight, item casts per fight, share of fights the player dies in).

    The score is DPS; given a situation (a bank, its opponent), it is the bank's tps_alive against that opponent's
    single target with its healing, and the deaths are the fights that scored 0. Without one, deaths is None."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / 'request.json').write_text(json.dumps(request))
        command = [str(ROOT / 'build/arena-sim'), 'sim', '--request', str(tmp / 'request.json'),
                   '--output', str(tmp / 'result.json'), '--threads', str(threads)]
        if situation:
            bank, opponent = situation
            hps = opponent.get('healing_hps')
            scenario = {'targets': 1, 'duration': request['encounter']['duration'],
                        'variation': request['encounter']['durationVariation'], 'fights': iterations,
                        'seed': request['simOptions']['randomSeed'], 'scale': 1.0, 'target': opponent['target']}
            if hps is not None:
                scenario['healing_hps'] = float(hps['1'] if isinstance(hps, dict) else hps)
            if bank.get('starting_rage'):
                scenario['starting_rage'] = float(bank['starting_rage'][0])
            (tmp / 'bank.json').write_text(json.dumps({'scenarios': [scenario], 'metric': 'tps_alive'}))
            command[1:2] = ['bank', '--bank', str(tmp / 'bank.json'), '--results', str(tmp / 'fights')]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)
        result = json.loads((tmp / 'result.json').read_text())
        deaths = None
        if situation:
            row = result['scenarios'][0]
            values = row['dps_values']
            score, sd = sum(values) / len(values), statistics.pstdev(values)
            deaths = sum(1 for v in values if v == 0) / len(values)
            result = json.loads((tmp / 'fights' / row['result']).read_text())
        player = result['raidMetrics']['parties'][0]['players'][0]
    casts = {}
    for a in player['actions']:
        item = a['id'].get('itemId')
        if item:
            casts[item] = casts.get(item, 0) + sum(t.get('casts') or 0 for t in a['targets']) / iterations
    if not situation:
        score, sd = player['dps']['avg'], player['dps'].get('stdev', 0)
    return score, sd, casts, deaths


def without(request, drop):
    variant = copy.deepcopy(request)
    c = G.player(variant)['consumables']
    for field in list(c):
        if isinstance(c[field], list):
            c[field] = [x for x in c[field] if x not in drop]
        elif c[field] in drop:
            del c[field]
    return variant


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('profile')
    ap.add_argument('--snapshot', type=Path, help='price folder to read instead of fetching prices')
    ap.add_argument('--bosses', type=int, default=13)
    ap.add_argument('--hours', type=float, default=3.0)
    ap.add_argument('--drop', default='', help='comma-separated consumable ids to leave out together')
    ap.add_argument('--iterations', type=int, default=20000)
    ap.add_argument('--threads', type=int, default=20)
    ap.add_argument('--bank', type=Path, help='bank whose --situation scores a tank (e.g. profiles/banks/tank_all.json)')
    ap.add_argument('--situation', help="the bank opponent to score on (e.g. 'Raid boss')")
    args = ap.parse_args()
    if bool(args.bank) != bool(args.situation):
        ap.error('--bank and --situation go together')
    situation = None
    if args.bank:
        bank = json.loads(args.bank.read_text())
        opponent = next((o for o in bank['opponents'] if o['name'] == args.situation), None)
        if opponent is None:
            ap.error(f"{args.bank} has no situation {args.situation!r}")
        situation = (bank, opponent)
    metric = 'TPS' if situation else 'DPS'
    db = json.loads(G.DB.read_text())
    cons = {c['id']: c for c in db['consumables']}
    request = copy.deepcopy(json.loads((ROOT / 'profiles' / f'{args.profile}.json').read_text())['request'])
    request['encounter'].update(duration=210, durationVariation=90)
    request['simOptions'] = {'iterations': args.iterations, 'randomSeed': 20261206}
    used = G.player(request)['consumables']
    items = [i for v in used.values() for i in (v if isinstance(v, list) else [v])]
    if args.snapshot:
        snapshot = args.snapshot
    else:
        names = {i: cons[i]['name'] for i in items}
        for i in items:
            names.update({j: name for j, name, _ in TURN_INS.get(i, ('', (), 0))[1]})
        snapshot = fetch(names)
    listed, as_of = listings(snapshot)
    buff = {i: (cons[i].get('itemEffects') or [{}])[0].get('buffId') for i in items}
    length = durations(b for b in buff.values() if b)

    base, sd, casts, died = simulate(request, args.iterations, args.threads, situation)
    bare, _, _, bare_died = simulate(without(request, set(items)), args.iterations, args.threads, situation)
    se = math.sqrt(2) * sd / math.sqrt(args.iterations)  # bound: ignores the shared seeds' correlation
    rows = {}
    for item in items:
        dps, _, _, deaths = simulate(without(request, {item}), args.iterations, args.threads, situation)
        ms = length.get(buff[item], 0)
        if ms < LONG_BUFF_MS:
            ms = TYPE_MINUTES.get(cons[item].get('type'), 0) * 60_000 or ms
        if ms >= LONG_BUFF_MS:
            units = min(args.bosses, math.ceil(args.hours * 3_600_000 / ms))
            how = f'{ms / 60000:g}-min buff'
        else:
            units = casts.get(item, 0) * args.bosses
            how = f'{casts.get(item, 0):.2f} a fight'
        unit, src = unit_price(item, listed) or (None, 'no price')
        rows[item] = {'name': cons[item]['name'], 'dps': base - dps, 'units': units, 'how': how, 'unit': unit,
                      'src': src, 'gold': unit * units if unit is not None else None, 'deaths': deaths}
        print(f"  {cons[item]['name']}: {base - dps:+.1f} {metric}", file=sys.stderr, flush=True)
    order = sorted(rows.values(), key=lambda r: -(r['dps'] / r['gold']) if r['gold'] else (0 if r['gold'] is None else -1e9))
    dies = f' (dies in {died:.1%} and {bare_died:.1%} of fights)' if situation else ''
    against = f"{args.situation} of {args.bank.name}" if situation else 'one level-63 target'
    print(f'{args.profile}: {base:.1f} {metric} with every consumable, {bare:.1f} with none{dies}; one consumable\'s '
          f'{metric} is +-{se:.1f} at most (1 SE, {args.iterations} fights of 120-300 s against {against})')
    print(f'Prices: Horde auction house, {snapshot} (as of {as_of}). Raid: {args.bosses} bosses in {args.hours:g} hours.')
    extra = ' Deaths without it |' if situation else ''
    print(f'| Item | {metric} | Use | Units/raid | Unit price (g) | Gold/raid | {metric} per 10 g |{extra}')
    print('|---|---|---|---|---|---|---|' + ('---|' if situation else ''))
    for r in order:
        unit = f"{r['unit']:.2f} ({r['src']})" if r['unit'] is not None else r['src']
        gold = f"{r['gold']:.1f}" if r['gold'] is not None else '?'
        per = f"{10 * r['dps'] / r['gold']:.2f}" if r['gold'] else '-'
        tail = f" {r['deaths']:.1%} |" if situation else ''
        print(f"| {r['name']} | {r['dps']:+.1f} | {r['how']} | {r['units']:.1f} | {unit} | {gold} | {per} |{tail}")
    total = sum(r['gold'] for r in order if r['gold'])
    print(f'Total: {total:.0f} gold a raid ({total / args.bosses:.1f} a boss) for the priced items.')
    if args.drop:
        drop = {int(x) for x in args.drop.split(',')}
        dps, _, _, deaths = simulate(without(request, drop), args.iterations, args.threads, situation)
        saved = sum(rows[i]['gold'] or 0 for i in drop if i in rows)
        dies = f', dies in {deaths:.1%}' if situation else ''
        print(f"Without {', '.join(cons[i]['name'] for i in sorted(drop))}: {dps:.1f} {metric} ({dps - base:+.1f}{dies}), "
              f'{total - saved:.0f} gold a raid ({-saved:+.0f}).')


if __name__ == '__main__':
    main()
