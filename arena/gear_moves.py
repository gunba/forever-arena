"""Gear moves for a build, scored on a fight bank: single-item swaps and item-set combinations, screened in stages and
applied best first. Used by tools/gear-search.py and tools/gear-conditions.py.

A move is a tuple of (equipment slot, catalog item) pairs worn together. Each is tried from a base request and kept
only if it gains through every screening stage; confirmed moves are then applied best first, each kept only while
the combined build still gains 0.5 DPS. Single-item swaps cannot find a set bonus that needs several pieces at
once (on 20 November the rogue's searches never tried Stormshroud's three pieces together, worth about 50 DPS), so
every item set is also tried as combinations of its legal pieces."""
import copy, functools, itertools, json, os
from pathlib import Path

import bank as banks
import profiles as PR

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'build/db.json'
# The engine the scores use; use_engine sets another.
ENGINE = ROOT / 'build/arena-sim'
THREADS = int(os.environ.get('THREADS', '4'))
WORKERS = int(os.environ.get('WORKERS', '5'))
# Equipment index -> the catalog's slot.
SLOTS = {0: 'head', 1: 'neck', 2: 'shoulder', 3: 'back', 4: 'chest', 5: 'wrist', 6: 'hands', 7: 'waist', 8: 'legs',
         9: 'feet', 10: 'finger1', 11: 'finger1', 12: 'trinket1', 13: 'trinket1', 14: 'mainhand', 15: 'offhand',
         16: 'ranged'}
SLOT_NAMES = ['Head', 'Neck', 'Shoulder', 'Back', 'Chest', 'Wrist', 'Hands', 'Waist', 'Legs', 'Feet', 'Ring 1',
              'Ring 2', 'Trinket 1', 'Trinket 2', 'Main hand', 'Off hand', 'Ranged']


def use_engine(path):
    """Scores and legality checks run on this engine from now on. A long job sets a copy of build/arena-sim: a new build
    or a round's launch replaces that file, which fails a job under way ("Text file busy") or switches its engine part
    way."""
    global ENGINE
    ENGINE = PR.ENGINE = Path(path)


def player(request):
    return request['raid']['parties'][0]['players'][0]


def equipment(request):
    return player(request)['equipment']['items']


def one_set(request):
    """The request without its item swap set and the actions that swap to it or back."""
    request = copy.deepcopy(request)
    p = player(request)
    p.pop('itemSwap', None)
    p.pop('enableItemSwap', None)
    for key in ('prepullActions', 'priorityList'):
        if key in p['rotation']:
            p['rotation'][key] = [a for a in p['rotation'][key] if 'itemSwap' not in (a.get('action') or {})]
    return request


def on_use_items():
    return {i['id'] for i in json.loads(DB.read_text())['items'] if any('onUse' in e for e in i.get('itemEffects') or [])}


class Scorer:
    """Scores requests on a bank, under a condition: the encounter's area types and its targets' creature type and
    family."""

    def __init__(self, bank, areas=(), mob_type=None, family='CreatureFamilyUnknown'):
        self.bank, self.areas, self.mob_type, self.family = bank, list(areas), mob_type, family

    def encounter(self, request):
        """The request on the bank's encounter, with the condition's creature type in place of the bank's when it
        names one."""
        request = banks.bank_encounter(request, self.bank)
        request['encounter']['areaTypes'] = list(self.areas)
        target = request['encounter']['targets'][0]
        if self.mob_type:
            target['mobType'] = self.mob_type
        target['creatureFamily'] = self.family
        return request

    def score(self, request, fights, seed):
        """The bank's scaled DPS over all fights, and the mean DPS at each target count."""
        out = banks.run(ENGINE, self.encounter(request), banks.scenarios(self.bank, seed, fights, ablate=False), THREADS)
        sc = out['scenarios']
        total = sum(s['mean_dps'] * s['scale'] * s['fights'] for s in sc) / sum(s['fights'] for s in sc)
        by = {}
        for s in sc:
            by.setdefault(s['targets'], []).append((s['mean_dps'], s['fights']))
        return total, {k: sum(d * f for d, f in v) / sum(f for _, f in v) for k, v in sorted(by.items())}

    def many(self, requests, fights, seed):
        """The bank's scaled DPS of each request, all on the same fights."""
        scores = banks.run_batch(ENGINE, [self.encounter(r) for r in requests],
                                 banks.scenarios(self.bank, seed, fights, ablate=False), THREADS * WORKERS)
        for score in scores:
            if score.get('error'):
                raise ValueError(score['error'])
        return [score['dps'] for score in scores]


@functools.cache
def stone_counterparts():
    """Each sharpening stone's weightstone of the same damage bonus, and the reverse. A weightstone fits only blunt
    weapons and a sharpening stone only edged ones, so a swap to the other kind of weapon must change the stone too."""
    stones = [c for c in json.loads(DB.read_text()).get('consumables', []) if (c.get('temporaryEnchant') or {}).get('weaponDamage')]
    return {a['id']: b['id'] for a in stones for b in stones if a['temporaryEnchant']['weaponDamage'] == b['temporaryEnchant']['weaponDamage']
            and a.get('weaponSubclassMask') != b.get('weaponSubclassMask')}


def label(move):
    return ' + '.join(f'{SLOT_NAMES[s]}: {i["name"]}' for s, i in move)


def wear(request, move, policy, on_use):
    """wear_all for one move."""
    return wear_all(request, [move], policy, on_use)[0]


def wear_all(request, moves, policy, on_use):
    """For each move, the request with its items in their slots, keeping each worn enchant where it still fits (a
    two-hander empties the off hand) and changing a weapon's stone for its counterpart when the new weapon cannot take
    it, and a cast at the top of the priority list for each item with an on-use effect, which the rotation does not
    otherwise use; None if not legal or if it changes nothing. The moves' legality is checked together, as starting the
    engine takes far longer than a check."""
    worn = equipment(request)
    built = {}
    for n, move in enumerate(moves):
        if all(slot < len(worn) and worn[slot].get('id') == item['id'] for slot, item in move):
            continue
        built[n] = copy.deepcopy(request)
        items = equipment(built[n])
        for slot, item in move:
            old = items[slot] if slot < len(items) else {}
            items[slot] = {'id': item['id'], **({'enchant': old['enchant']} if old.get('enchant') else {})}
            if slot == 14 and str(item.get('kind', '')).startswith('TwoHand'):
                items[15] = {}
    problems = dict(zip(built, PR.legality_many(list(built.values()), policy))) if built else {}

    def improve(change):
        """Apply change(n, a copy of build n) to every build that is not legal, and keep it where it leaves fewer
        problems; change returns whether it did anything."""
        trials = {}
        for n in [n for n in built if problems[n]]:
            trial = copy.deepcopy(built[n])
            if change(n, trial):
                trials[n] = trial
        for (n, trial), left in zip(trials.items(), PR.legality_many(list(trials.values()), policy) if trials else ()):
            if len(left) < len(problems[n]):
                built[n], problems[n] = trial, left

    def without_enchant(part):
        def change(n, trial):
            return part < len(moves[n]) and equipment(trial)[moves[n][part][0]].pop('enchant', None) is not None
        return change

    def other_stone(key):
        def change(n, trial):
            consumables = player(trial).get('consumables', {})
            if consumables.get(key) not in stone_counterparts():
                return False
            consumables[key] = stone_counterparts()[consumables[key]]
            return True
        return change

    for part in range(max(map(len, moves), default=0)):
        improve(without_enchant(part))
    for key in ('mhImbueId', 'ohImbueId'):
        improve(other_stone(key))
    for n, build in built.items():
        for _, item in moves[n]:
            cast = {'action': {'castSpell': {'spellId': {'itemId': item['id']}}}}
            if item['id'] in on_use and cast not in player(build)['rotation']['priorityList']:
                player(build)['rotation']['priorityList'].insert(0, cast)
    return [built[n] if n in built and not problems[n] else None for n in range(len(moves))]


def screen(scorer, base, moves, policy, on_use, steps):
    """Tries each (group, move) from base on each (fights, seed, keep) step in turn and returns (gain, group, move) for
    those kept after the last; keep(rows) picks the rows a step passes on."""
    built = wear_all(base, [move for _, move in moves], policy, on_use)
    rows = [(0.0, g, m, r) for (g, m), r in zip(moves, built) if r is not None]
    for fights, seed, keep in steps:
        if not rows:
            break
        reference, _ = scorer.score(base, fights, seed)
        scores = scorer.many([r for *_, r in rows], fights, seed)
        rows = keep([(score - reference, g, m, r) for score, (_, g, m, r) in zip(scores, rows)])
        print(f'  {fights} fights: base {reference:.1f}, {len(rows)} kept', flush=True)
    return [(gain, g, m) for gain, g, m, _ in rows]


def near(margin):
    return lambda rows: [r for r in rows if r[0] > -margin]


def near_best(margin, count):
    """The best count rows of each group within margin of the base: near(margin) alone keeps nearly every move of a
    slot left empty, since anything beats nothing there."""
    def keep(rows):
        by = {}
        for row in rows:
            if row[0] > -margin:
                by.setdefault(row[1], []).append(row)
        return [r for v in by.values() for r in sorted(v, key=lambda r: -r[0])[:count]]
    return keep


def gaining(rows):
    return [r for r in rows if r[0] > 0]


def best_per_group(count):
    def keep(rows):
        by = {}
        for row in rows:
            by.setdefault(row[1], []).append(row)
        return [r for v in by.values() for r in sorted(v, key=lambda r: -r[0])[:count] if r[0] > 0]
    return keep


def apply_best(scorer, base, confirmed, policy, on_use, fights, seed):
    """Applies confirmed (gain, group, move)s best first, each kept only while the combined build gains 0.5 DPS; a
    move sharing a slot with one applied is skipped. Returns the build and the moves applied."""
    current, (current_score, _), applied, taken = base, scorer.score(base, fights, seed), [], set()
    for gain, _, move in sorted(confirmed, key=lambda c: -c[0]):
        slots = {s for s, _ in move}
        if gain < 0.5 or slots & taken:
            continue
        trial = wear(current, move, policy, on_use)
        if trial is None:
            continue
        trial_score, _ = scorer.score(trial, fights, seed)
        if trial_score > current_score + 0.5:
            current, current_score = trial, trial_score
            taken |= slots
            applied.append({'move': label(move), 'items': [[s, i['id']] for s, i in move],
                            'combined': round(trial_score, 2)})
    return current, applied


def slot_moves(catalog, base, min_ilvl=55):
    """Every legal rare-or-better item of min_ilvl or more, without random suffixes, alone in every slot it fits."""
    worn = {s: e.get('id') for s, e in enumerate(equipment(base))}
    return [(slot, ((slot, item),)) for slot, name in SLOTS.items() for item in catalog['slots'].get(name, [])
            if not item.get('random_suffixes') and item.get('ilvl', 0) >= min_ilvl
            and item.get('quality') in ('Rare', 'Epic', 'Legendary') and item['id'] != worn.get(slot)]


def set_moves(catalog, base):
    """For each item set with two or more pieces legal for the build: every combination of two or more of them when
    there are five or fewer, else every combination of two or three and the whole set; a ring or trinket piece takes
    the first of its two slots another piece of the move has not."""
    db = json.loads(DB.read_text())['items']
    legal = {}
    for name, items in catalog['slots'].items():
        for item in items:
            if not item.get('random_suffixes'):
                legal.setdefault(item['id'], (name, item))
    pieces = {}
    for i in db:
        if i.get('setId') and i['id'] in legal:
            pieces.setdefault((i['setId'], i.get('setName')), []).append(legal[i['id']])
    moves = []
    for (set_id, _), found in pieces.items():
        if len(found) < 2:
            continue
        sizes = range(2, len(found) + 1) if len(found) <= 5 else [2, 3, len(found)]
        for size in sizes:
            for combo in itertools.combinations(found, size):
                move, used = [], set()
                for name, item in combo:
                    slot = next((s for s, n in SLOTS.items() if n == name and s not in used), None)
                    if slot is None:
                        break
                    used.add(slot)
                    move.append((slot, item))
                else:
                    moves.append((f'set:{set_id}', tuple(move)))
    return moves
