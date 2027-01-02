#!/usr/bin/env python3
"""Evolve warrior builds by random changes. tune() climbs from one build of a search workspace (./tune there). Run as a
program, it evolves several designs at once: talents, rotation and weapons change together, each design in an island of
its own, so that a design far from the best known build gets the same tuning before they are compared.

    python3 arena/evolve.py SETUP OUT [--minutes 60] [--threads 20] [--seed 1]
      SETUP is a JSON file:
        base       a RaidSimRequest: the raid, encounter, consumables and everything the builds do not change
        targets    {"1": 1.0}: the shares of fights by number of enemies, with duration [min, max], and scales and
                   bare_adds as in an arena bank
        outfits    {name: {"equipment": [17 items], "mhImbueId": id, "ohImbueId": id}}
        islands    [{"name", "talents", "outfits": [names it may wear, the first to start], "rotation",
                     "need": {talent: points it keeps}, "never": [talents it stays out of]}]
        playable   true to try only rules the player's addon could follow (build_identity.unplayable)
      OUT is a folder: best/NAME.request.json for each island, log.txt and state.json (a run started again with the same
      OUT goes on from it).

Every generation each island's build gets a few dozen random changes, all simulated together: first on a few fights,
then the better ones on more, and the best replaces the build when it gains on fresh fights beyond chance. Changes are
new thresholds, conditions dropped, added or moved, rules added, dropped, moved or borrowed from another island, talent
points moved and another outfit, one to five at a time."""
import argparse, copy, json, math, random, statistics, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bank as B
from build_identity import unplayable
from workshop import E, cast

# A run keeps its class's trees beside the source it pinned.
TREES = json.loads(next(p for p in (ROOT / 'talents.json', ROOT / 'upstream/ui/sim/talents/trees/warrior.json') if p.exists()).read_text())
NODES = [(t, i, n['fieldName'], n['location']['rowIdx'], n['maxPoints'],
          next((m['fieldName'] for m in tree['talents'] if m['location'] == n.get('prereqLocation')), None))
         for t, tree in enumerate(TREES) for i, n in enumerate(tree['talents'])]
MAXIMUM = {name: most for _, _, name, _, most, _ in NODES}
# Talents that change no damage here: points go there only to open a row.
IDLE = {'deflection', 'improvedHamstring', 'boomingVoice', 'lingeringRage', 'piercingHowl', 'bloodCraze', 'enrage', 'goreDrinker',
        'improvedIntercept', 'shieldSpecialization', 'ironWill', 'anticipation', 'improvedRevenge', 'lastStand', 'masterOfDefense',
        'improvedDisarm', 'defiance', 'improvedSunderArmor', 'vanguard', 'improvedShieldBash', 'improvedShieldWall',
        'concussionBlow'}
ABILITIES = ['Bloodthirst', 'MortalStrike', 'Whirlwind', 'Slam', 'Overpower', 'Execute', 'Rend', 'Hamstring', 'Pummel', 'SpearingStrike',
             'HeroicStrike', 'RecklessSwings', 'DeathWish', 'Bloodrage', 'BerserkerRage', 'BattleStance', 'BerserkerStance']
AREA = ['Cleave', 'SweepingStrikes', 'ThunderClap']
SHIELD = ['ShieldSlam', 'Revenge', 'ShieldBlock', 'DefensiveStance']


def points(text):
    parts = (text.split('-') + ['', '', ''])[:3]
    return {name: int(parts[t][i]) if i < len(parts[t]) else 0 for t, i, name, *_ in NODES}


def text_of(ranks):
    trees = [''.join(str(ranks[name]) for t, _, name, *_ in NODES if t == tree).rstrip('0') for tree in range(3)]
    return '-'.join(trees).rstrip('-')


def legal(ranks):
    if sum(ranks.values()) != 51:
        return False
    below = {}
    for t, _, name, row, *_ in NODES:
        below.setdefault(t, [0] * 8)[row] += ranks[name]
    return all(not ranks[name] or (sum(below[t][:row]) >= 5 * row and (pre is None or ranks[pre] == MAXIMUM[pre]))
               for t, _, name, row, _, pre in NODES)


def allowed(ranks, island):
    return legal(ranks) and all(ranks[n] >= p for n, p in island.get('need', {}).items()) and not any(
        ranks[n] for n in island.get('never', []))


def player(request):
    return request['raid']['parties'][0]['players'][0]


class Evolver:
    def __init__(self, setup, rng, engine, threads, policy=None):
        self.setup, self.rng, self.engine, self.threads, self.policy = setup, rng, engine, threads, policy
        self.many = set(setup['targets']) != {'1'} or bool(setup.get('replays'))
        low, high = setup.get('duration', [120, 300])
        self.bank = {'targets': setup['targets'], 'duration_min': low, 'duration_max': high, 'scales': setup.get('scales', {}),
                     'metric': 'dps', **{key: setup[key] for key in ('bare_adds', 'replays') if setup.get(key)}}
        self.base = B.bank_encounter(setup['base'], self.bank)

    def request(self, build):
        request = copy.deepcopy(self.base)
        p, outfit = player(request), self.setup['outfits'][build['outfit']]
        p['talentsString'], p['rotation'] = build['talents'], build['rotation']
        p['equipment'] = {'items': outfit['equipment']}
        for key in ('mhImbueId', 'ohImbueId'):
            p['consumables'].pop(key, None)
            if outfit.get(key):
                p['consumables'][key] = outfit[key]
        return request

    def values(self, builds, fights, seed):
        """Each build's score in every fight, or None for one that fails."""
        rows = B.run_batch(self.engine, [self.request(b) for b in builds], B.scenarios(self.bank, seed, fights, ablate=False), self.threads,
                           policy=self.policy, values=True)
        return [None if r.get('error') else [v * s['scale'] for s in r['scenarios'] for v in s['dps_values']] for r in rows]

    # Conditions -------------------------------------------------------------------------------------------------------

    def atom(self):
        r = self.rng
        main = r.choice(['Bloodthirst', 'MortalStrike', 'Whirlwind', 'Slam', 'Overpower', 'SpearingStrike'])
        aura = r.choice(['Flurry', 'OverpowerReady', 'RecklessSwings', 'DeathWish', 'Recklessness', 'BattleStance', 'BerserkerStance'])
        choices = [(4, f'rage >= {r.randrange(10, 95, 5)}'), (3, f'rage <= {r.randrange(10, 95, 5)}'),
                   (3, f'cd({main}) >= {r.choice([.5, 1, 1.5, 2, 3, 4.5])}s'), (1, f'cd({main}) <= {r.choice([.5, 1, 1.5, 2, 3])}s'),
                   (2, f'up({aura})'), (2, f'not up({aura})'), (1, 'execute'), (3, 'not execute'),
                   (1, f'mh >= {r.choice([.3, .5, 1, 1.5, 2])}s'), (1, f'mh <= {r.choice([.3, .5, 1, 1.5])}s'),
                   (1, f'dot(Rend) <= {r.choice([1, 3, 6, 9])}s'), (1, f'dot(Rend) >= {r.choice([.5, 1, 3])}s'),
                   (1, f'left >= {r.choice([3, 6, 10, 20])}s'), (.5, f'left <= {r.choice([10, 20, 35, 60])}s')]
        if self.many:
            choices += [(3, f'targets >= {r.choice([2, 3, 4, 5, 6])}'), (3, f'targets <= {r.choice([1, 2, 3, 4])}')]
        return E(r.choices([c for _, c in choices], [w for w, _ in choices])[0])

    def rule(self, island):
        names = ABILITIES + (AREA if self.many else []) + (SHIELD if 'shield' in island['name'] else [])
        name = self.rng.choice(names)
        parts = [self.atom() for _ in range(self.rng.choice([1, 1, 2, 2, 3]))]
        return cast(name, parts[0] if len(parts) == 1 else {'and': {'vals': parts}})

    # Changes: each returns a description, or None when it could do nothing ----------------------------------------------

    def rows(self, build):
        return [(key, i, e) for key in ('prepullActions', 'priorityList') for i, e in enumerate(build['rotation'].get(key, []))]

    def constants(self, build):
        found = []

        def walk(x, where):
            if isinstance(x, dict):
                if 'const' in x and isinstance(x['const'], dict):
                    found.append((x['const'], where))
                else:
                    for v in x.values():
                        walk(v, where)
            elif isinstance(x, list):
                for v in x:
                    walk(v, where)
        for key, i, e in self.rows(build):
            walk(e['action'].get('condition'), f'{key}[{i}]')
            if key == 'prepullActions':
                walk(e.get('doAtValue'), f'{key}[{i}].at')
        return found

    def threshold(self, build, island):
        found = self.constants(build)
        if not found:
            return None
        const, where = self.rng.choice(found)
        old = const['val']
        number = old.rstrip('ms')
        try:
            value = float(number)
        except ValueError:
            return None
        unit = old[len(number):]
        if unit == 'ms':
            value, unit = value / 1000, 's'
        sign = self.rng.choice([-1, 1])
        if unit == 's':
            step = self.rng.choice([.1, .2, .3, .5, 1, 2]) * (1 if abs(value) < 8 else 3 if abs(value) < 40 else 10)
            value = value + sign * step
            value = min(max(value, -12), -.01) if where.endswith('.at') else max(value, 0)
        else:
            value = max(0, value + sign * (self.rng.choice([1, 2, 3, 5, 8, 12, 20]) if value > 10 else 1))
        const['val'] = f'{value:g}{unit}'
        return f'{where}: {old} -> {const["val"]}' if const['val'] != old else None

    def lists(self, build):
        found = []

        def walk(x, where):
            if isinstance(x, dict):
                for k in ('and', 'or'):
                    if isinstance(x.get(k), dict) and x[k].get('vals'):
                        found.append((x[k]['vals'], where))
                for v in x.values():
                    walk(v, where)
            elif isinstance(x, list):
                for v in x:
                    walk(v, where)
        for key, i, e in self.rows(build):
            walk(e['action'].get('condition'), f'{key}[{i}]')
        return found

    def loosen(self, build, island):
        found = [f for f in self.lists(build) if len(f[0]) > 1]
        if not found:
            return None
        vals, where = self.rng.choice(found)
        vals.pop(self.rng.randrange(len(vals)))
        return f'{where}: condition dropped'

    def tighten(self, build, island):
        key, i, e = self.rng.choice(self.rows(build))
        new, old = self.atom(), e['action'].get('condition')
        if old is None:
            e['action']['condition'] = new
        elif 'and' in old and self.rng.random() < .85:
            old['and']['vals'].append(new)
        elif 'or' in old and self.rng.random() < .5:
            old['or']['vals'].append(new)
        else:
            e['action']['condition'] = {self.rng.choice(['and', 'and', 'or']): {'vals': [old, new]}}
        return f'{key}[{i}]: condition added {json.dumps(new)[:90]}'

    def replace(self, build, island):
        found = self.lists(build)
        if not found:
            return None
        vals, where = self.rng.choice(found)
        vals[self.rng.randrange(len(vals))] = self.atom()
        return f'{where}: condition replaced'

    def move(self, build, island):
        rows = build['rotation']['priorityList']
        i = self.rng.randrange(len(rows))
        j = min(len(rows) - 1, max(0, i + self.rng.choice([-6, -4, -3, -2, -1, 1, 2, 3, 4, 6])))
        rows.insert(j, rows.pop(i))
        return f'rule {i} to {j}' if i != j else None

    def drop(self, build, island):
        key, i, e = self.rng.choice(self.rows(build))
        if key == 'prepullActions' and 'move' in e['action']:
            return None
        del build['rotation'][key][i]
        return f'{key}[{i}] dropped'

    def prepare(self, build, island):
        """A cast before the pull."""
        name = self.rng.choice(['Charge', 'BattleStance', 'BerserkerStance', 'BerserkerRage', 'Bloodrage', 'RecklessSwings', 'DeathWish',
                                'Recklessness', 'HeroicStrike', 'Cleave', 'SweepingStrikes', 'Slam'])
        at = -self.rng.choice([.1, .3, .5, .9, 1.2, 1.6, 2.2, 3.1, 4.6, 6.2, 9])
        build['rotation']['prepullActions'].append({**cast(name), 'doAtValue': E(f'-{-at}s')})
        return f'pre-pull {name} at {at}s'

    def add(self, build, island):
        rows = build['rotation']['priorityList']
        at = self.rng.randrange(len(rows) + 1)
        rows.insert(at, self.rule(island))
        return f'rule added at {at}: {json.dumps(rows[at])[:140]}'

    def split(self, build, island):
        """A second copy of a rule above it, with one more condition."""
        rows = build['rotation']['priorityList']
        i = self.rng.randrange(len(rows))
        twin = copy.deepcopy(rows[i])
        old = twin['action'].get('condition')
        twin['action']['condition'] = {'and': {'vals': [*([old] if old else []), self.atom()]}}
        rows.insert(max(0, i - self.rng.choice([1, 2, 3, 5])), twin)
        return f'rule {i} copied upwards'

    def borrow(self, build, island):
        other = self.rng.choice([o for o in self.islands if o is not island])
        rows = build['rotation']['priorityList']
        source = other['build']['rotation']['priorityList']
        at = self.rng.randrange(len(rows) + 1)
        rows.insert(at, copy.deepcopy(self.rng.choice(source)))
        return f'rule borrowed from {other["name"]} at {at}'

    def retalent(self, build, island):
        start = points(build['talents'])
        for _ in range(400):
            ranks = dict(start)
            if self.rng.random() < .35:
                # Fill or empty one talent outright.
                name = self.rng.choice([n for n in ranks if n not in IDLE])
                change = MAXIMUM[name] - ranks[name] if ranks[name] < MAXIMUM[name] else -ranks[name]
                ranks[name] += change
            else:
                change = 0
                for _ in range(self.rng.choice([1, 1, 2, 2, 3, 4, 5])):
                    name = self.rng.choice([n for n in ranks if ranks[n]])
                    ranks[name] -= 1
                    change -= 1
            while change > 0:
                name = self.rng.choice([n for n in ranks if ranks[n]])
                ranks[name] -= 1
                change -= 1
            while change < 0:
                name = self.rng.choice([n for n in ranks if ranks[n] < MAXIMUM[n] and (n not in IDLE or self.rng.random() < .15)])
                ranks[name] += 1
                change += 1
            if ranks != start and allowed(ranks, island):
                build['talents'] = text_of(ranks)
                return 'talents ' + ' '.join(f'{n}{ranks[n] - start[n]:+d}' for n in ranks if ranks[n] != start[n])
        return None

    def dress(self, build, island):
        others = [o for o in island['outfits'] if o != build['outfit']]
        if not others:
            return None
        build['outfit'] = self.rng.choice(others)
        return 'outfit ' + build['outfit']

    def tidy(self, build, seed, loss=.5):
        """The build without the rules and conditions that carry no weight, as long as it loses less than loss DPS."""
        def without(spots):
            smaller = copy.deepcopy(build)
            lists = [vals for vals, _ in self.lists(smaller)]
            gone = {key: [i for k, i in spots if k == key] for key, _ in spots}
            for key, places in gone.items():
                vals = smaller['rotation'][key] if isinstance(key, str) else lists[key]
                for i in sorted(places, reverse=True):
                    if isinstance(key, str) or len(vals) > 1:
                        del vals[i]
            return smaller
        spots = [(key, i) for key, i, e in self.rows(build) if 'move' not in e['action']]
        spots += [(n, i) for n, (vals, _) in enumerate(self.lists(build)) if len(vals) > 1 for i in range(len(vals))]
        # Most rules and conditions plainly matter, which a few fights show; the rest are measured on more.
        for fights, least in ((250, 3), (1000, 0)):
            own, *rows = self.values([build, *(without([s]) for s in spots)], fights, seed + fights)
            light = [(*gain(v, own), s) for v, s in zip(rows, spots) if v is not None]
            light = sorted([row for row in light if row[0] > -.25 - least * row[1]], key=lambda row: -row[0])
            spots = [s for _, _, s in light]
        light = spots
        while light:
            smaller = without(light)
            mine, theirs = self.values([smaller, build], 4000, seed + 5000)
            if mine is not None and gain(mine, theirs)[0] > -loss:
                return smaller, len(light)
            light = light[:len(light) * 2 // 3]
        return build, 0

    def mutate(self, build, island):
        build = copy.deepcopy(build)
        kinds = [(30, self.threshold), (8, self.loosen), (12, self.tighten), (7, self.replace), (8, self.move), (4, self.drop), (9, self.add),
                 (3, self.prepare), (5, self.split), (5, self.borrow if len(self.islands) > 1 else self.add),
                 (island.get('retalent', 10), self.retalent), (2, self.dress)]
        done = []
        for _ in range(self.rng.choices([1, 2, 3, 5], [50, 27, 15, 8])[0]):
            change = self.rng.choices([k for _, k in kinds], [w for w, _ in kinds])[0]
            if said := change(build, island):
                done.append(said)
        if not done or (self.setup.get('playable') and unplayable(build['rotation'])):
            return None
        return build, '; '.join(done)

    def generation(self, islands, mutants, fights, say):
        """Random changes to every island's build, all simulated together: on a few fights, the better ones on more, the
        best two on most. A build is replaced when one gains more than chance explains on the fights after the first screen."""
        pool = []  # (island, build, what changed)
        for island in islands:
            made = 0
            for _ in range(mutants * 6):
                if made < mutants and (mutant := self.mutate(island['build'], island)):
                    pool.append((island, *mutant))
                    made += 1
        seeds, scored = self.rng.randrange(1, 10**6) * 10**4, {}
        for step, number in enumerate(fights):
            active = [i for i in islands if any(p[0] is i for p in pool)]
            if not active:
                return
            values = self.values([i['build'] for i in active] + [p[1] for p in pool], number, seeds + step * 3000)
            own, kept = {i['name']: v for i, v in zip(active, values)}, []
            for island in active:
                rows = []
                for p, v in zip(pool, values[len(active):]):
                    if p[0] is island and v is not None:
                        key = id(p[1])
                        mine, theirs = scored.get(key, ([], []))
                        # The first step only screens: its winners are the lucky ones, so its fights count for nothing later.
                        scored[key] = (mine + v, theirs + own[island['name']]) if step else ([], [])
                        rows.append((*gain(v, own[island['name']]), p))
                rows.sort(key=lambda r: -r[0])
                if step == 0:
                    kept += [p for g, e, p in rows[:max(3, mutants // 4)] if g > -2 * e]
                elif step == 1:
                    kept += [p for g, e, p in rows[:2] if g > 0]
                else:
                    best = max(((*gain(*scored[id(p[1])]), p) for _, _, p in rows), key=lambda r: r[0], default=None)
                    if best and best[0] > max(.25, 1.8 * best[1]):
                        island['build'], island['kept'] = best[2][1], island.get('kept', 0) + 1
                        say(f'{island["name"]}: {best[0]:+.2f} +-{best[1]:.2f}  {best[2][2][:260]}')
            pool = kept


def gain(mine, theirs):
    """Mean paired gain and its standard error."""
    differences = [a - b for a, b in zip(mine, theirs)]
    return statistics.fmean(differences), statistics.stdev(differences) / math.sqrt(len(differences))


def tune(build, out, minutes=10, targets=None, talents=False, mutants=24, fights=(120, 400, 1600), seed=None):
    """Climb from a candidate of a search workspace by random changes to its rotation, and with talents=True to its talents,
    on private fights, for a number of minutes. Writes the best build to out at every gain and returns it, tidied of rules
    and conditions that carry no weight. targets ({2: .5, 4: .5}) replaces the round's shares of fights."""
    import workshop
    bank, rules = workshop._bank(), workshop.load(workshop.root() / 'rules.json')
    complete, _ = workshop.arena.canonical(workshop.root(), build)
    request = workshop.request(build)
    worn, used = player(request)['equipment']['items'], player(request)['consumables']
    setup = {'base': request, 'targets': {str(n): float(s) for n, s in targets.items()} if targets else bank['targets'],
             'duration': [bank['duration_min'], bank['duration_max']], 'scales': bank.get('scales', {}), 'bare_adds': bank.get('bare_adds'),
             'replays': None if targets else bank.get('replays'),
             'outfits': {'own': {'equipment': worn, 'mhImbueId': used.get('mhImbueId'), 'ohImbueId': used.get('ohImbueId')}},
             'playable': (rules.get('identity') or {}).get('playable')}
    rng = random.Random(seed)
    evolver = Evolver(setup, rng, workshop.root() / 'engine/arena-sim', workshop.THREADS, workshop.root() / 'gear-policy.json')
    island = {'name': Path(out).stem, 'outfits': ['own'], 'retalent': 10 if talents else 0,
              'build': {'talents': complete['talents'], 'outfit': 'own', 'rotation': complete['rotation']}}
    evolver.islands, begun = [island], time.time()

    def write():
        workshop.save({**build, 'talents': island['build']['talents'], 'rotation': island['build']['rotation']}, out)

    def say(line):
        write()
        print(time.strftime('%H:%M:%S'), line, flush=True)
    start, rounds = copy.deepcopy(island['build']), 0
    while time.time() - begun < minutes * 60:
        evolver.generation([island], mutants, fights, say)
        rounds += 1
    island['build'], dropped = evolver.tidy(island['build'], rng.randrange(1, 10**6) * 10**4)
    write()
    mine, theirs = evolver.values([island['build'], start], 4000, rng.randrange(1, 10**6) * 10**4)
    print(f'{rounds} rounds of {mutants} changes, {dropped} idle rules and conditions dropped; on 4,000 fresh fights '
          '{:+.2f} +-{:.2f} over the start'.format(*gain(mine, theirs)), flush=True)
    return workshop.load(out)


def tune_command(arguments):
    """./tune in a workspace."""
    parser = argparse.ArgumentParser(prog='./tune', description=tune.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('build', type=Path, help='candidate JSON to start from')
    parser.add_argument('out', type=Path, help='file for the best build')
    parser.add_argument('--minutes', type=float, default=10)
    parser.add_argument('--targets', help="shares of fights by number of enemies, such as 2=.5,4=.5; the round's own by default")
    parser.add_argument('--talents', action='store_true', help='move talent points too')
    parser.add_argument('--seed', type=int)
    args = parser.parse_args(arguments)
    shares = {int(n): float(s) for n, s in (pair.split('=') for pair in args.targets.split(','))} if args.targets else None
    tune(json.loads(args.build.read_text()), args.out, args.minutes, shares, args.talents, seed=args.seed)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('setup', type=Path)
    parser.add_argument('out', type=Path)
    parser.add_argument('--minutes', type=float, default=60)
    parser.add_argument('--threads', type=int, default=20)
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--mutants', type=int, default=24, help='changes tried a generation for each island')
    parser.add_argument('--fights', type=int, nargs=3, default=[120, 400, 1600], help='fights of the three steps')
    parser.add_argument('--cull', nargs='*', default=['0.25:0.78', '0.45:0.87', '0.7:0.94'],
                        help='SHARE:LEAST pairs: after that share of the time, designs below that part of the best DPS stop')
    parser.add_argument('--engine', type=Path, default=ROOT / 'build/arena-sim')
    args = parser.parse_args()
    (args.out / 'best').mkdir(parents=True, exist_ok=True)
    engine = args.out / 'arena-sim'
    engine.write_bytes(args.engine.read_bytes())
    engine.chmod(0o755)
    setup, rng = json.loads(args.setup.read_text()), random.Random(args.seed)
    evolver, state = Evolver(setup, rng, engine, args.threads), args.out / 'state.json'
    if state.exists():
        saved = json.loads(state.read_text())
        islands, number = saved['islands'], saved['generation']
    else:
        islands, number = [{**i, 'build': {'talents': i['talents'], 'outfit': i['outfits'][0], 'rotation': i['rotation']}, 'kept': 0}
                           for i in setup['islands']], 0
        for island in islands:
            if not allowed(points(island['talents']), island):
                raise SystemExit(f'{island["name"]}: talents {island["talents"]} are not legal for it')
    evolver.islands = islands
    log = (args.out / 'log.txt').open('a')

    def say(line):
        line = time.strftime('%H:%M:%S ') + line
        print(line, flush=True)
        log.write(line + '\n')
        log.flush()

    def standings():
        for island, row in zip(islands, evolver.values([i['build'] for i in islands], 4000, 5000000001)):
            island['dps'] = statistics.fmean(row) if row else None
            (args.out / 'best' / f'{island["name"]}.request.json').write_text(json.dumps(evolver.request(island['build'])))
        state.write_text(json.dumps({'islands': islands, 'generation': number}))
        say(f'generation {number}: ' + ', '.join(f'{i["name"]} {i["dps"] or 0:.1f} ({i["build"]["talents"]}, {i["build"]["outfit"]}, {i["kept"]} kept)'
                                                 for i in sorted(islands, key=lambda i: -(i['dps'] or 0))))

    standings()
    begun = last = time.time()
    end, culls = begun + args.minutes * 60, [tuple(map(float, c.split(':'))) for c in args.cull]
    while time.time() < end:
        number += 1
        while culls and time.time() - begun > culls[0][0] * args.minutes * 60:
            standings()
            least = culls.pop(0)[1] * max(i['dps'] or 0 for i in islands)
            for island in islands:
                if not island.get('stopped') and (island['dps'] or 0) < least:
                    island['stopped'] = True
                    say(f'{island["name"]} stops at {island["dps"] or 0:.1f}')
        evolver.generation([i for i in islands if not i.get('stopped')], args.mutants, args.fights, say)
        if time.time() - last > 240:
            standings()
            last = time.time()
    for island in islands:
        if not island.get('stopped'):
            island['build'], dropped = evolver.tidy(island['build'], rng.randrange(1, 10**6) * 10**4)
            say(f'{island["name"]}: {dropped} rules and conditions dropped')
            standings()


if __name__ == '__main__':
    main()
