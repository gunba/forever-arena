#!/usr/bin/env python3
"""Stat weights for ForeverGear from the official WoWSims engine, measured on arena builds.

Each profile is an arena run's confirmed winner, scored on the run's own fight bank (its target counts, lengths,
starting rages and calibrated scales) as in the arena. A stat's weight is the paired score change per point of
it, added to the player as WoWSims adds its stat-weight probes (Player.bonus_stats, the same fights for every
probe), divided by the change per point of Strength. Hit and expertise stop counting at a cap, so they are
probed upward only, as WoWSims does; hit is also measured as a curve over hit totals (cap_models.hit_pct).

A tank profile scores threat on its run's bank (<key>_threat). <key>_lambda_X adds X times the relative change
in time to die: the player's health over the damage it takes per second in the bank's 300 s single-target guard
fight, as ForeverGear's tank profiles did before.

The output is ForeverGear's weight export (schema 2): weights per point as items show them, *_pct per 1%,
normalised so Strength = 1. It has no weapon speed models, weapon skill weights or item and enchant effect
values; ForeverGear uses its flat weapon DPS weight and its own estimates for those.

usage: tools/forevergear-weights.py --out FILE KEY=RUN[:tank] ...
  RUN is a run directory or its name under ~/.cache/forever-arena/runs; :tank marks a tank profile.
  --fights N   fights per probe (default 20000)"""
import argparse, collections, copy, datetime, json, math, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import bank as banks

RUNS = Path.home() / '.cache/forever-arena/runs'
ENGINE = ROOT / 'build/arena-sim'
SEED = 9301000001
HEALTH, MELEE_HIT = 29, 12   # proto Stat and PseudoStat indices of the sheet's health and melee hit %

# name: (proto Stat index or None, PseudoStat index or None, step, upward only, probe points per item point). Percents
# go in as the percent PseudoStats items state; haste as HasteRating, 10 per percent.
PROBES = {
    'str': (0, None, 10, False, 1), 'agi': (1, None, 10, False, 1), 'sta': (2, None, 10, False, 1),
    'ap': (14, None, 20, False, 1),
    'hit_pct': (None, 12, 1, True, 1), 'crit_pct': (None, 14, 1, False, 1), 'haste_pct': (19, None, 10, False, 10),
    'expertise_pct': (None, 27, 1, True, 1), 'weapon_damage': (37, None, 4, False, 1),
    'mh_weapon_dps': (None, 0, 5, False, 1), 'oh_weapon_dps': (None, 1, 5, False, 1),
    'armor': (27, None, 100, False, 1), 'defense': (22, None, 5, False, 1), 'dodge_pct': (None, 4, 1, False, 1),
    'parry_pct': (None, 5, 1, False, 1), 'block_pct': (None, 16, 1, False, 1), 'block_value': (24, None, 10, False, 1),
}
DPS_STATS = ['str', 'agi', 'ap', 'hit_pct', 'crit_pct', 'haste_pct', 'expertise_pct', 'weapon_damage', 'mh_weapon_dps']
TANK_STATS = DPS_STATS + ['sta', 'armor', 'defense', 'dodge_pct', 'parry_pct', 'block_pct', 'block_value']
HIT_RATING_PER_PCT = 10
# Hit totals the curve reaches: 1% steps to 12% (past the 8% cap on specials and single-wield swings), then for dual
# wielders 2% steps to 30% (past the 27% white cap). Beyond the last point ForeverGear repeats the last value.
HIT_SINGLE, HIT_DUAL = list(range(1, 13)), list(range(1, 13)) + list(range(14, 31, 2))
LAMBDAS = (0.5, 1)


def run_dir(name):
    path = Path(name)
    return path if path.is_dir() else RUNS / name


def player_of(request):
    return request['raid']['parties'][0]['players'][0]


def with_bonus(request, name, amount):
    request = copy.deepcopy(request)
    bonus = player_of(request).setdefault('bonusStats', {})
    values = bonus.setdefault('stats', [0.0] * 39)
    pseudo = bonus.setdefault('pseudoStats', [0.0] * 37)
    stat, ps = PROBES[name][:2]
    if stat is not None:values[stat] += amount
    else:pseudo[ps] += amount
    return request


def score(request, spec, threads):
    out = banks.run(ENGINE, request, spec, threads)
    return sum(s['mean_dps'] * s['scale'] * s['fights'] for s in out['scenarios']) / sum(s['fights'] for s in out['scenarios'])


def gear_hit(request):
    """Melee hit % from the equipped items' own stats. ForeverGear adds the hit on the gear it scans to the curve's
    base, so the base is the rest: talents, buffs, race, enchants and set bonuses."""
    db = json.loads((ROOT / 'upstream/assets/database/db.json').read_text())
    worn = collections.Counter(i['id'] for i in player_of(request).get('equipment', {}).get('items', []) if i.get('id'))
    total = 0.0
    for item in db['items']:
        if item['id'] in worn:
            stats = ((item.get('scalingOptions') or {}).get('0') or {}).get('stats') or {}
            pseudo = item.get('pseudoStats') or []
            total += worn[item['id']] * (stats.get('17', 0) / HIT_RATING_PER_PCT + (pseudo[MELEE_HIT] if len(pseudo) > MELEE_HIT else 0))
    return total


def sheet(request):
    out = subprocess.run([ENGINE, 'stats', '--request', '/dev/stdin'], input=json.dumps(request), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)['finalStats']


def measure(key, run, tank, fights, threads):
    rules = json.loads((run / 'rules.json').read_text())
    request = json.loads((run / 'winner-request.json').read_text())
    bank = rules['bank']
    style = (rules.get('identity') or {}).get('weapon_style', '')
    spec = banks.scenarios(bank, SEED, fights, ablate=False)
    survival = None
    if tank:
        guard = next(g for g in banks.guards(bank) if g['metric'] == 'dtps')
        survival = banks.parse_scenarios(guard, SEED + 50_000_000, max(fights // 4, 2000))
    items = player_of(request).get('equipment', {}).get('items', [])
    dual = not tank and 'two' not in style and len(items) > 15 and items[15].get('id')
    stats = (TANK_STATS if tank else DPS_STATS) + (['oh_weapon_dps'] if dual else [])

    def values(req):
        threat = score(req, spec, threads)
        if survival is None:return threat, None
        return threat, sheet(req)['stats'][HEALTH] / max(score(req, survival, threads), 1e-9)

    base = values(request)
    slopes = {}
    for name in stats:
        step, upward = PROBES[name][2], PROBES[name][3]
        up = values(with_bonus(request, name, step))
        down = base if upward else values(with_bonus(request, name, -step))
        span = step if upward else 2 * step
        slopes[name] = [None if u is None else (u - d) / span for u, d in zip(up, down)]
        print(f'{key} {name}: {slopes[name]}', file=sys.stderr, flush=True)
    own_hit = sheet(request)['pseudoStats'][MELEE_HIT]
    base_hit = max(own_hit - gear_hit(request), 0)
    totals = [base_hit] + [t for t in (HIT_DUAL if dual else HIT_SINGLE) if t > base_hit]
    at = [values(with_bonus(request, 'hit_pct', t - own_hit))[0] for t in totals]
    curve = [(high, (b - a) / (high - low)) for low, high, a, b in zip(totals, totals[1:], at, at[1:])]

    variants = [(f'{key}_threat', 0)] + [(f'{key}_lambda_{str(l).replace(".", "_")}', l) for l in LAMBDAS] if tank else [(key, 0)]
    profiles = {}
    for name, lam in variants:
        def value(slope):
            v = slope[0] / base[0]
            return v + lam * slope[1] / base[1] if lam else v
        unit = value(slopes['str'])
        weights = {s: round(value(slopes[s]) / unit * PROBES[s][4], 3) for s in stats}
        if 'two' in style:
            weights['two_hand_weapon_dps'] = weights.pop('mh_weapon_dps')
        # The curve is threat or damage alone: survival does not depend on hit.
        segments = [[round(high, 2), round(slope / base[0] / unit, 3)] for high, slope in curve]
        segments[-1][0] = None
        weights['cap_models'] = {'hit_pct': {
            'segments': segments, 'base': round(base_hit, 2), 'reference_total': round(own_hit, 2),
            'note': f'value per 1% up to each listed hit total, measured from {base_hit:.1f}% (the build without its '
                    f'items\' hit; its own total is {own_hit:.1f}%) to {totals[-1]}%; totals past that are worth the last '
                    'value'}}
        player = player_of(request)
        weights['meta'] = {'class': 'WARRIOR', 'main_stat': 'str', 'race': player['race'].removeprefix('Race'),
                           'run': run.name, 'talents': player['talentsString'],
                           'reference': {'health': round(sheet(request)['stats'][HEALTH]), 'melee_hit_pct': round(own_hit, 2)},
                           **({'lambda': lam} if lam else {})}
        profiles[name] = weights
    return profiles


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--fights', type=int, default=20000)
    parser.add_argument('--threads', type=int, default=20)
    parser.add_argument('profiles', nargs='+', help='KEY=RUN[:tank]')
    args = parser.parse_args()
    profiles, sources = {}, []
    for item in args.profiles:
        key, rest = item.split('=', 1)
        name, _, kind = rest.partition(':')
        run = run_dir(name)
        profiles.update(measure(key, run, kind == 'tank', args.fights, args.threads))
        sources.append(f'{key}: {run.name}')
    commit = subprocess.run(['git', '-C', ROOT / 'upstream', 'rev-parse', '--short=10', 'HEAD'], capture_output=True,
                            text=True).stdout.strip()
    export = {
        'schema': 2, 'class': 'WARRIOR',
        'source': f'WoWSims Forever {commit} (official engine; forever-arena tools/forevergear-weights.py), '
                  f'{datetime.date.today().isoformat()}: arena winners on their own fight banks, {args.fights} paired '
                  'fights per probe. ' + '; '.join(sources),
        'units': 'Weights are per point as items show it, normalised so Strength = 1. *_pct = per 1%; armor per armor '
                 'point; defense per Defense point; block_value per point; weapon_damage per "+N Weapon Damage"; '
                 '*_weapon_dps per point of weapon DPS; ap = "+N Attack Power"; haste_pct per 1% attack speed.',
        'tank_merge': '<tank>_lambda_X = % threat on the arena tank bank + X * % longer time to die (health / damage '
                      'taken per second in its 300 s single-target fight); <tank>_threat is threat alone.',
        'profiles': profiles,
    }
    args.out.write_text(json.dumps(export, indent=1) + '\n')
    print(f'wrote {args.out}: {", ".join(profiles)}')


if __name__ == '__main__':
    main()
