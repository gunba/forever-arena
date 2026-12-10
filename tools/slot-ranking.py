#!/usr/bin/env python3
"""Ranks every legal item for some slots of a build by the DPS it gives there, each item alone in its slot against the
build as it is (rotation, talents, consumables and the other slots unchanged; a two-hander empties the off hand).

    tools/slot-ranking.py PROFILE RUN [--start REQUEST] [--slots mainhand,offhand] [--screen 1000] [--fights 10000]
                          [--within 15] [--min-ilvl 55] [--out FILE]
      SLOTS are catalog slot names (head, neck, ..., mainhand, offhand, ranged) or rings and trinkets for both of
      theirs. RUN is a run directory or name, or a single-target bank file such as profiles/banks/single.json, as for
      tools/gear-search.py. Every item is scored on --screen paired fights; those within --within DPS of their slot's
      best are scored again on --fights fresh paired fights. THREADS (4) and WORKERS (5) come from the environment.

Writes the ranking to --out (default ~/.cache/forever-arena/gear-search/PROFILE.SLOTS.json) and prints it. Items
upstream's database lacks (engine/items/wowhead.json) are marked new, with the effects the engine does not model."""
import argparse, json, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import bank as B
import gear_moves as G
import profiles as PR

OUT = Path.home() / '.cache/forever-arena/gear-search'
INDEX = {name: [i] for i, name in G.SLOTS.items()} | {'rings': [10, 11], 'trinkets': [12, 13]}
WEAPONS = {1: 'Axe', 2: 'Dagger', 3: 'Fist', 4: 'Mace', 6: 'Polearm', 7: 'Shield', 8: 'Staff', 9: 'Sword'}
HANDS = {1: 'main hand', 2: 'one-hand', 3: 'off hand', 4: 'two-hand'}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('profile')
    parser.add_argument('run')
    parser.add_argument('--start')
    parser.add_argument('--slots', default='mainhand,offhand')
    parser.add_argument('--screen', type=int, default=1000)
    parser.add_argument('--fights', type=int, default=10000)
    parser.add_argument('--within', type=float, default=15)
    parser.add_argument('--min-ilvl', type=int, default=55)
    parser.add_argument('--out')
    args = parser.parse_args()
    if args.run.endswith('.json'):
        bank = B.load_spec(args.run)
        if set(bank['targets']) != {'1'}:
            raise SystemExit('a bank file is uncalibrated, so only a single-target one can score builds; give a run instead')
    else:
        run = Path(args.run) if '/' in args.run else Path.home() / '.cache/forever-arena/runs' / args.run
        bank = json.loads((run / 'rules.json').read_text())['bank']
        G.ENGINE = run / 'engine/arena-sim'
    profile = PR.load(args.profile)
    policy = PR.policy_for(profile)
    start = json.loads(Path(args.start).read_text()) if args.start else profile['request']
    slots = args.slots.split(',')
    out = Path(args.out) if args.out else OUT / f'{args.profile}.{"_".join(slots)}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    G.ENGINE = Path(shutil.copy2(G.ENGINE, out.parent / f'{out.stem}.arena-sim'))
    scorer = G.Scorer(bank, areas=start['encounter'].get('areaTypes') or [])
    catalog = PR.catalog_for(start, policy)
    listed = {i['id']: i for items in catalog['slots'].values() for i in items}
    on_use = G.on_use_items()
    db = {i['id']: i for i in json.loads(G.DB.read_text())['items']}
    extra = json.loads((ROOT / 'engine/items/wowhead.json').read_text())
    unmodelled = {int(k): v for k, v in extra.get('unmodelled', {}).items()}
    upstream = {i['id'] for i in json.loads((ROOT / 'upstream/assets/database/db.json').read_text())['items']}
    worn = G.equipment(start)
    ranking = {}
    for name in slots:
        for index in INDEX[name]:
            items = [i for i in catalog['slots'].get(G.SLOTS[index], []) if not i.get('random_suffixes')
                     and i.get('ilvl', 0) >= args.min_ilvl and i.get('quality') in ('Rare', 'Epic', 'Legendary')]
            rows = [(i, G.wear(start, ((index, i),), policy, on_use)) for i in items if i['id'] != worn[index].get('id')]
            rows = [(i, r) for i, r in rows if r is not None]
            print(f'{G.SLOT_NAMES[index]}: {len(rows)} items', flush=True)
            scored = {}
            for fights, seed in ((args.screen, 9191000001), (args.fights, 9292000001)):
                reference, _ = scorer.score(start, fights, seed)
                scores = scorer.many([r for _, r in rows], fights, seed)
                scored = {i['id']: (s - reference, fights) for (i, _), s in zip(rows, scores)} | {
                    k: v for k, v in scored.items() if k not in {i['id'] for i, _ in rows}}
                best = max((s for s, _ in scored.values()), default=0)
                rows = [(i, r) for i, r in rows if scored[i['id']][0] > min(best, 0) - args.within]
                print(f'  {fights} fights: base {reference:.1f}, {len(rows)} kept', flush=True)
            table = [{'id': worn[index]['id'], 'name': db[worn[index]['id']]['name'], 'gain': 0.0, 'fights': args.fights, 'worn': True}]
            table += [{'id': k, 'name': db[k]['name'], 'gain': round(g, 2), 'fights': f} for k, (g, f) in scored.items()]
            for row in table:
                item = db[row['id']]
                row.update({'dps': round(reference + row['gain'], 1), 'ilvl': item['scalingOptions']['0'].get('ilvl'),
                            'type': WEAPONS.get(item.get('weaponType'), ''), 'hand': HANDS.get(item.get('handType'), ''),
                            'speed': item.get('weaponSpeed'), 'new': row['id'] not in upstream,
                            'not_modelled': unmodelled.get(row['id'], []),
                            'effect_not_simulated': bool(listed.get(row['id'], {}).get('effect_not_simulated'))})
            table.sort(key=lambda r: (-r['fights'], -r['gain']))
            ranking[G.SLOT_NAMES[index]] = table
    out.write_text(json.dumps(ranking, indent=1))
    for slot, table in ranking.items():
        print(f'\n{slot} (gain against the worn item; fights)')
        for r in table:
            print(f"  {r['gain']:+7.1f} {r['fights']:6d}  {r['name']} ({r['id']}) {r['hand']} {r['type']} {r['speed']} ilvl {r['ilvl']}"
                  f"{' NEW' if r['new'] else ''}{' WORN' if r.get('worn') else ''}{' NOT MODELLED: ' + ' / '.join(r['not_modelled']) if r['not_modelled'] else ''}"
                  f"{' EFFECT NOT SIMULATED' if r['effect_not_simulated'] and not r['not_modelled'] else ''}")


if __name__ == '__main__':
    main()
