#!/usr/bin/env python3
"""The best gear for a build under each fight condition an item effect can depend on: the kind of area the fight is
in (area type), and the targets' creature type and creature family.

A build is first made the best it can be under no condition (the encounter in no area, its targets of no creature
type or family): every legal rare-or-better item of item level 55 or more is tried in every slot of the build's main
set, screened on 400 paired fights, the near ones rescored on 3,000, the best three a slot confirmed on 10,000 fresh
fights and applied together, best first, each kept only while the combined build still gains. Its swap set and
rotation stay as they are.

Then each condition on its own (one area type, one creature type or one creature family, the rest none) is scored
from that neutral build: each legal item whose effect names the condition is tried in every slot it fits, on 3,000
paired fights under the condition; the ones that gain are confirmed on 10,000 fresh fights and applied best first
as above. An item with an on-use effect gets an unconditional cast of it at the top of the priority list, since the
rotation does not otherwise use it. Mountainous, Wasteland and Giant are not conditions here: no item names them.

The fights are the run's bank (its target counts, lengths and scales); every score is the bank's scaled DPS, and the
per-target-count DPS of each confirmed build is kept so the rules can say where a swap pays. With --single-target
the bank keeps its fight lengths but every fight has one target, and the build's swap set and swap actions are
removed, so one set of gear is worn throughout.

    tools/gear-conditions.py PROFILE RUN [--single-target] [--only CONDITION ...] [--skip-neutral]
      RUN is a run directory or its name under ~/.cache/forever-arena/runs; THREADS (4) and WORKERS (5) come from
      the environment.

Writes ~/.cache/forever-arena/gear-conditions/PROFILE/: neutral.request.json, conditions.json (each condition's
swaps, its scores and per-target-count DPS) and rules.md."""
import argparse, copy, json, os, shutil, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import bank as banks
import profiles as PR

# A copy of build/arena-sim made at the start: launching an arena round rebuilds that file, which would fail the
# runs of a job already under way ("Text file busy") or switch it to another engine part way.
BIN = ROOT / 'build/arena-sim'
DB = ROOT / 'upstream/assets/database/db.json'
OUT = Path.home() / '.cache/forever-arena/gear-conditions'
THREADS = int(os.environ.get('THREADS', '4'))
WORKERS = int(os.environ.get('WORKERS', '5'))
# Equipment index -> the catalog's slot.
SLOTS = {0: 'head', 1: 'neck', 2: 'shoulder', 3: 'back', 4: 'chest', 5: 'wrist', 6: 'hands', 7: 'waist', 8: 'legs',
         9: 'feet', 10: 'finger1', 11: 'finger1', 12: 'trinket1', 13: 'trinket1', 14: 'mainhand', 15: 'offhand',
         16: 'ranged'}
SLOT_NAMES = ['Head', 'Neck', 'Shoulder', 'Back', 'Chest', 'Wrist', 'Hands', 'Waist', 'Legs', 'Feet', 'Ring 1',
              'Ring 2', 'Trinket 1', 'Trinket 2', 'Main hand', 'Off hand', 'Ranged']
AREAS = {1: 'ForestGrassland', 3: 'Snowy', 4: 'Desert', 5: 'Swamp', 7: 'Haunted', 8: 'Cavernous', 9: 'Volcanic',
         10: 'StrongholdsCities'}
MOB_TYPES = {1: 'Beast', 2: 'Demon', 3: 'Dragonkin', 4: 'Elemental', 6: 'Humanoid', 7: 'Mechanical', 8: 'Undead'}
FAMILIES = {1: 'Naga', 2: 'Satyr', 3: 'Aquatic', 4: 'EarthElemental', 5: 'FireElemental', 6: 'MountainGiant',
            7: 'Swine', 8: 'Plant', 9: 'Troll', 10: 'Orc', 11: 'Ogre', 12: 'Wolf', 13: 'Worgen', 14: 'Murloc',
            15: 'Furbolg', 16: 'Dwarf', 17: 'Dinosaur', 18: 'Serpentine'}


def conditions():
    """{name: (encounter area types, target mob type, target creature family, the db field and value naming it)}."""
    out = {'none': ([], 'MobTypeUnknown', 'CreatureFamilyUnknown', None)}
    for v, n in AREAS.items():
        out[f'area:{n}'] = ([f'AreaType{n}'], 'MobTypeUnknown', 'CreatureFamilyUnknown', ('areaTypes', v))
    for v, n in MOB_TYPES.items():
        out[f'type:{n}'] = ([], f'MobType{n}', 'CreatureFamilyUnknown', ('mobTypes', v))
    for v, n in FAMILIES.items():
        out[f'family:{n}'] = ([], 'MobTypeUnknown', f'CreatureFamily{n}', ('creatureFamilies', v))
    return out


def equipment(request):
    return request['raid']['parties'][0]['players'][0]['equipment']['items']


def rotation(request):
    return request['raid']['parties'][0]['players'][0]['rotation']


def one_set(request):
    """The request without its item swap set and the actions that swap to it or back."""
    request = copy.deepcopy(request)
    player = request['raid']['parties'][0]['players'][0]
    player.pop('itemSwap', None)
    player.pop('enableItemSwap', None)
    for key in ('prepullActions', 'priorityList'):
        if key in player['rotation']:
            player['rotation'][key] = [a for a in player['rotation'][key] if 'itemSwap' not in (a.get('action') or {})]
    return request


class Scorer:
    def __init__(self, bank, condition):
        self.bank, (self.areas, self.mob_type, self.family, _) = bank, condition

    def encounter(self, request):
        request = banks.bank_encounter(request, self.bank)
        request['encounter']['areaTypes'] = list(self.areas)
        target = request['encounter']['targets'][0]
        target['mobType'], target['creatureFamily'] = self.mob_type, self.family
        return request

    def score(self, request, fights, seed):
        """The bank's scaled DPS over all fights, and the mean DPS at each target count."""
        out = banks.run(BIN, self.encounter(request), banks.scenarios(self.bank, seed, fights, ablate=False), THREADS)
        sc = out['scenarios']
        total = sum(s['mean_dps'] * s['scale'] * s['fights'] for s in sc) / sum(s['fights'] for s in sc)
        by = {}
        for s in sc:
            by.setdefault(s['targets'], []).append((s['mean_dps'], s['fights']))
        return total, {k: sum(d * f for d, f in v) / sum(f for _, f in v) for k, v in sorted(by.items())}

    def many(self, requests, fights, seed):
        with ThreadPoolExecutor(WORKERS) as pool:
            return list(pool.map(lambda r: self.score(r, fights, seed)[0], requests))


def variant(request, slot, item, policy, on_use):
    """The request with item in slot, keeping the worn enchant where it still fits (a two-hander empties the off hand),
    and a cast of the item at the top of the priority list if it has an on-use effect; None if not legal."""
    request = copy.deepcopy(request)
    worn = equipment(request)[slot] if slot < len(equipment(request)) else {}
    equipment(request)[slot] = {'id': item['id'], **({'enchant': worn['enchant']} if worn.get('enchant') else {})}
    if slot == 14 and str(item.get('kind', '')).startswith('TwoHand'):
        equipment(request)[15] = {}
    if PR.legality(request, policy):
        equipment(request)[slot].pop('enchant', None)
    if PR.legality(request, policy):
        return None
    if item['id'] in on_use:
        cast = {'action': {'castSpell': {'spellId': {'itemId': item['id']}}}}
        if cast not in rotation(request)['priorityList']:
            rotation(request)['priorityList'].insert(0, cast)
    return request


def apply_best(scorer, base, confirmed, policy, on_use, fights, seed):
    """Applies confirmed (gain, slot, item) swaps best first, each kept only while the combined build gains 0.5 DPS."""
    current, (current_score, _), applied = base, scorer.score(base, fights, seed), []
    for gain, slot, item in sorted(confirmed, key=lambda c: -c[0]):
        if gain < 0.5 or any(a['slot'] == slot for a in applied):
            continue
        trial = variant(current, slot, item, policy, on_use)
        if trial is None:
            continue
        trial_score, _ = scorer.score(trial, fights, seed)
        if trial_score > current_score + 0.5:
            current, current_score = trial, trial_score
            applied.append({'slot': slot, 'slot_name': SLOT_NAMES[slot], 'item': item['name'], 'id': item['id'],
                            'combined': round(trial_score, 2)})
    return current, applied


def screen(scorer, base, jobs, policy, on_use, steps):
    """Screens (slot, item) jobs from base on each (fights, seed, keep) step in turn and returns (gain, slot, item)
    for those still gaining after the last; keep(rows) picks the rows a step passes on."""
    with ThreadPoolExecutor(WORKERS) as pool:
        built = [(s, i, r) for (s, i), r in zip(jobs, pool.map(lambda j: variant(base, j[0], j[1], policy, on_use), jobs))
                 if r is not None]
    rows = [(0.0, s, i, r) for s, i, r in built]
    for fights, seed, keep in steps:
        reference, _ = scorer.score(base, fights, seed)
        scores = scorer.many([r for *_, r in rows], fights, seed)
        rows = keep([(score - reference, s, i, r) for score, (_, s, i, r) in zip(scores, rows)])
        print(f'  {fights} fights: base {reference:.1f}, {len(rows)} kept', flush=True)
    return [(gain, s, i) for gain, s, i, _ in rows]


def best_per_slot(count):
    def keep(rows):
        by = {}
        for row in rows:
            by.setdefault(row[1], []).append(row)
        return [r for v in by.values() for r in sorted(v, key=lambda r: -r[0])[:count] if r[0] > 0]
    return keep


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('profile')
    parser.add_argument('run')
    parser.add_argument('--single-target', action='store_true', help='fights against one target, with one set of gear')
    parser.add_argument('--only', nargs='*', help='conditions to score, such as area:Snowy or family:Orc')
    parser.add_argument('--skip-neutral', action='store_true', help='start from the neutral build already written')
    args = parser.parse_args()
    run = Path(args.run) if '/' in args.run else Path.home() / '.cache/forever-arena/runs' / args.run
    bank = json.loads((run / 'rules.json').read_text())['bank']
    profile = PR.load(args.profile)
    policy = PR.policy_for(profile)
    start = profile['request']
    if args.single_target:
        bank = {**bank, 'targets': {'1': 1.0}}
        start = one_set(start)
    out = OUT / (args.profile + ('_single' if args.single_target else ''))
    out.mkdir(parents=True, exist_ok=True)
    global BIN
    BIN = Path(shutil.copy2(BIN, out / 'arena-sim'))
    db = json.loads(DB.read_text())['items']
    on_use = {i['id'] for i in db if any('onUse' in e for e in i.get('itemEffects') or [])}
    catalog = PR.catalog_for(start, policy)
    by_id = {i['id']: (slot, i) for slot, items in catalog['slots'].items() for i in items}
    every = conditions()
    neutral_scorer = Scorer(bank, every['none'])

    if args.skip_neutral:
        neutral = json.loads((out / 'neutral.request.json').read_text())
    else:
        print('neutral build', flush=True)
        base = start
        jobs = [(slot, item) for slot, name in SLOTS.items() for item in catalog['slots'].get(name, [])
                if not item.get('random_suffixes') and item.get('ilvl', 0) >= 55
                and item.get('quality') in ('Rare', 'Epic', 'Legendary')
                and item['id'] != (equipment(base)[slot].get('id') if slot < len(equipment(base)) else None)]
        confirmed = screen(neutral_scorer, base, jobs, policy, on_use, [
            (400, 8484000001, lambda rows: [r for r in rows if r[0] > -3]),
            (3000, 8585000001, best_per_slot(3)),
            (10000, 8686000001, best_per_slot(3))])
        neutral, applied = apply_best(neutral_scorer, base, confirmed, policy, on_use, 10000, 8686000001)
        (out / 'neutral.request.json').write_text(json.dumps(neutral))
        (out / 'neutral.json').write_text(json.dumps({'applied': applied}, indent=1))
        print('neutral swaps', applied, flush=True)

    results_path = out / 'conditions.json'
    results = json.loads(results_path.read_text()) if results_path.exists() else {}
    for name, condition in every.items():
        if args.only and name not in args.only:
            continue
        scorer = Scorer(bank, condition)
        field = condition[3]
        if field is None:
            jobs = []
        else:
            named = [i['id'] for i in db if field[1] in (i.get(field[0]) or [])]
            jobs = [(slot, by_id[i][1]) for i in named if i in by_id
                    for slot, slot_name in SLOTS.items() if slot_name == by_id[i][0]]
        print(f'{name}: {len(jobs)} item-slot pairs', flush=True)
        confirmed = screen(scorer, neutral, jobs, policy, on_use, [
            (3000, 8585000001, lambda rows: [r for r in rows if r[0] > 0]),
            (10000, 8686000001, lambda rows: [r for r in rows if r[0] > 0])]) if jobs else []
        best, applied = apply_best(scorer, neutral, confirmed, policy, on_use, 10000, 8686000001) if confirmed else (neutral, [])
        fresh = [scorer.score(r, 10000, 8787000001) for r in (neutral, best)]
        results[name] = {
            'items_tried': sorted({i['name'] for _, i in jobs}),
            'confirmed': [{'slot': SLOT_NAMES[s], 'item': i['name'], 'gain': round(g, 2)} for g, s, i in confirmed],
            'applied': applied,
            'neutral': {'dps': round(fresh[0][0], 2), 'by_targets': {k: round(v, 1) for k, v in fresh[0][1].items()}},
            'best': {'dps': round(fresh[1][0], 2), 'by_targets': {k: round(v, 1) for k, v in fresh[1][1].items()}},
        }
        results_path.write_text(json.dumps(results, indent=1))
        print(f'  {name}: {fresh[0][0]:.1f} -> {fresh[1][0]:.1f}', applied, flush=True)
    write_rules(out, results)


def write_rules(out, results):
    """rules.md: each condition's swaps from the neutral build with the gain on fresh fights (and, against more than
    one target, at one target and averaged over five or more), then every item confirmed to gain under a condition
    on its own, best first."""
    counts = sorted({int(k) for r in results.values() for k in r['best']['by_targets']})
    split = len(counts) > 1
    head = '| Condition | Swaps from the neutral build | DPS gain |' + (' 1 target | 5+ targets |' if split else '')
    lines = ['## Swaps', '', head, '|---|---|---|' + ('---|---|' if split else '')]
    for name, r in results.items():
        if not r['applied']:
            continue
        n = {int(k): v for k, v in r['neutral']['by_targets'].items()}
        b = {int(k): v for k, v in r['best']['by_targets'].items()}
        swaps = '; '.join(f"{a['slot_name']}: {a['item']}" for a in r['applied'])
        row = f"| {name} | {swaps} | {r['best']['dps'] - r['neutral']['dps']:+.1f} |"
        if split:
            many = [k for k in b if k >= 5]
            wide = sum(b[k] - n[k] for k in many) / len(many) if many else 0
            row += f" {b.get(1, 0) - n.get(1, 0):+.1f} | {wide:+.1f} |"
        lines.append(row)
    lines += ['', '## Every item that gains under a condition', '', '| Condition | Slot | Item | Gain on 10,000 fights |',
              '|---|---|---|---|']
    rows = [(c['gain'], name, c['slot'], c['item']) for name, r in results.items() for c in r['confirmed']]
    lines += [f'| {name} | {slot} | {item} | {gain:+.1f} |' for gain, name, slot, item in sorted(rows, reverse=True)]
    (out / 'rules.md').write_text('\n'.join(lines) + '\n')


if __name__ == '__main__':
    main()
