"""Fight banks of random lengths and target counts, and the APL entries that change nothing in them.

A bank spec (profiles/banks/general.json) gives the range of fight lengths, the share of fights at each
target count and the penalty for each unused APL entry. A run's bank also carries a scale per target count,
the starting build's DPS against the bank's fewest targets divided by its DPS at that count, measured once
when a lineage starts; a fight's score is its DPS times its count's scale, so every target count weighs by its
share of fights and the starting build scores its DPS against the fewest.

The engine's `bank` command runs the scenarios and removes each APL entry in turn to find the ones that
leave every fight unchanged (see engine/bank.go).

A bank with `replays` fights logged boss fights instead: in each, the enemies beside the boss come and go at the moments
they came into the logging player's reach and left it (engine/loggedadd.go). Every boss weighs the same, and a fight's
DPS is scaled so that the starting build averages the same against each. The bank's own lengths and target counts are
then only for its guard and for practice fights.
"""
import collections
import copy
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

# Fight-length bands for the breakdown, in seconds: short fights get narrow bands, where openers decide them. Past
# the last, bands run on in 60-second steps.
BANDS = (0, 10, 30, 60, 120, 180, 240, 300, 360, 420)


def band(seconds):
    """The start of the length band a fight of the given seconds falls in."""
    seconds = max(seconds, 0)
    if seconds < BANDS[-1]:
        return max(b for b in BANDS if b <= seconds)
    return BANDS[-1] + 60 * int((seconds - BANDS[-1]) // 60)
CALIBRATION_SEED = 7000000000
# A replay's fights last its logged length give or take this share, and its adds' times stretch along.
REPLAY_SPREAD = .08
# What a fight can score (engine/bank.go): the label agents read and a description. Every score field keeps
# its dps_ name whatever the metric.
METRICS = {
    'dps': ('DPS', 'damage per second'),
    'tps': ('TPS', 'threat per second over all targets'),
    'tps_min': ('TPS', 'threat per second on the least-threatened target, which with one target is all its threat per second'),
    'tps_alive': ('TPS', 'threat per second on the least-threatened target (with one target, all its threat per second) '
                  'in a fight the tank survives, and 0 in a fight where its health reaches 0, which counts as a wipe; '
                  'its healers heal it at a fixed rate'),
    'dtps': ('DTPS', 'damage taken per second'),
    'exchange': ('exchange', 'damage dealt per second over damage taken per second, times 1000, fight by fight: '
                 'which of two players with like health dies first'),
    'pvp': ('damage before death', 'damage dealt per second times the seconds your health lasts at the damage you take per '
            'second (health from the character sheet before combat), fight by fight: how much damage you deal before you '
            'would die, so health counts as much as damage dealt and damage avoided'),
    'clear': ('clear rate', 'the damage that went into the mobs\' health, overkill left out, over the time to kill them all '
              'and then eat back the health you lost; a pull in which your health reaches 0 scores 0'),
    # Read by runs from before WoWSims dropped fights that end on their targets' health (7b667d65ca); no new bank
    # can use it.
    'levelling': ('levelling DPS', 'mob health removed per second of play: the pull, the walk to it and eating back the '
                  'health it cost'),
}


def unit(bank):
    """The label of the bank's score, such as DPS or TPS."""
    return METRICS[(bank or {}).get('metric', 'dps')][0]


def guard_unit(guard):
    return METRICS[guard.get('metric', 'dps')][0]


def load_spec(path):
    """Read and check a bank spec."""
    spec = json.loads(Path(path).read_text())
    shares = {int(k): float(v) for k, v in spec['targets'].items()}
    low, high = float(spec['duration']['min']), float(spec['duration']['max'])
    if not shares or any(k < 1 or k > 20 or v <= 0 for k, v in shares.items()) or abs(sum(shares.values()) - 1) > 1e-9:
        raise ValueError('Bank target shares must be positive, for 1-20 targets, and sum to 1')
    metric = spec.get('metric', 'dps')
    if not 0 < low < high:
        raise ValueError('Bank lengths need 0 < min < max')
    # Length bands share out each target count's fights, each band's lengths uniform within it, so lengths can spread
    # over a wide range without long fights outnumbering short ones.
    bands = [(float(b['min']), float(b['max']), float(b['share'])) for b in spec['duration'].get('bands') or []]
    if bands and (any(not low <= a < b <= high or s <= 0 for a, b, s in bands) or abs(sum(s for *_, s in bands) - 1) > 1e-9
                  or min(a for a, *_ in bands) != low or max(b for _, b, _ in bands) != high):
        raise ValueError('Bank length bands need min < max inside the bank\'s range, covering its ends, with positive shares '
                         'that sum to 1')
    penalty = float(spec.get('unused_entry_penalty_pct', 0))
    if not 0 <= penalty < 10:
        raise ValueError('The unused-entry penalty is a percentage below 10')
    rage = [float(v) for v in spec.get('starting_rage') or []]
    if any(not 0 <= v <= 100 for v in rage) or len(set(rage)) != len(rage):
        raise ValueError('Bank starting rages are distinct values from 0 to 100')
    if metric == 'levelling':
        raise ValueError('A levelling bank needs fights that end on their targets\' health, which WoWSims dropped (7b667d65ca)')
    if metric not in METRICS or metric == 'dtps':
        raise ValueError(f'A bank scores dps, tps, tps_min, tps_alive, exchange, pvp or clear, not {metric}')
    rest = float(spec.get('rest_hps', 0))
    if (metric == 'clear') != (rest > 0):
        raise ValueError('A clear bank needs rest_hps, the health a second won back between pulls, and only a clear bank has it')
    # Eating back the most health a pull ever had missing, not what was missing at its end, values health kept
    # through the pull as a margin against what the simulation leaves out.
    low_point = spec.get('eat_low_point', False)
    if not isinstance(low_point, bool) or (low_point and metric != 'clear'):
        raise ValueError('eat_low_point is true or false, and true only for a clear bank')
    # Opponents (or situations) each have a target, a share of the fights and, optionally, their own target counts,
    # fight lengths and healing per second for the first player (a tank's healers in that kind of group).
    opponents = []
    for o in spec.get('opponents') or []:
        counts = {int(k): float(v) for k, v in (o.get('targets') or {'1': 1}).items()}
        span = o.get('duration')
        healing = o.get('healing_hps')
        healing = {int(k): float(v) for k, v in healing.items()} if isinstance(healing, dict) else healing
        if (any(k < 1 or k > 20 or v <= 0 for k, v in counts.items()) or abs(sum(counts.values()) - 1) > 1e-9
                or (span and not 0 < float(span['min']) < float(span['max']))
                or (isinstance(healing, dict) and (set(healing) != set(counts) or min(healing.values()) <= 0))
                or (healing is not None and not isinstance(healing, dict) and float(healing) <= 0)):
            raise ValueError(f'Opponent {o.get("name")}: target shares for 1-20 targets that sum to 1, a duration with '
                             '0 < min < max, and positive healing_hps (a number, or one per target count)')
        opponents.append({**o, 'targets': {str(k): counts[k] for k in sorted(counts)},
                          **({'duration': {'min': float(span['min']), 'max': float(span['max'])}} if span else {}),
                          **({'healing_hps': {str(k): v for k, v in sorted(healing.items())} if isinstance(healing, dict)
                              else float(healing)} if healing is not None else {})})
    if opponents:
        names = [o.get('name') for o in opponents]
        own_counts = any(o.get('targets') for o in spec['opponents'])
        if (len(set(names)) != len(names) or not all(isinstance(n, str) and n and '/' not in n for n in names)
                or any(float(o.get('share', 0)) <= 0 or not isinstance(o.get('target'), dict) for o in opponents)
                or abs(sum(float(o['share']) for o in opponents) - 1) > 1e-9 or (set(shares) != {1} and not own_counts)
                or any(o['target'].get('name') != o['name'] for o in opponents)):
            raise ValueError('A bank\'s opponents have distinct names without "/" that their targets carry, positive shares '
                             'that sum to 1 and a target each; without their own target counts the bank has single-target '
                             'fights only')
        if not any('1' in o['targets'] for o in opponents):
            raise ValueError('A bank needs single-target fights: they set the scale')
    reference = spec.get('scale_reference', 'own')
    if reference not in ('own', 'even_share') or (reference == 'even_share' and metric != 'tps_min'):
        raise ValueError('scale_reference is own, or even_share for the tps_min metric')
    floor = float(spec.get('defense_floor', 0))
    if not 0 <= floor <= 600:
        raise ValueError('A defense floor is a defense skill from 0 to 600')
    effective_health = bool(spec.get('effective_health', False))
    if effective_health and metric not in ('tps', 'tps_min', 'tps_alive'):
        raise ValueError('Effective health weighs a tank\'s threat: it needs the tps, tps_min or tps_alive metric')
    guard_list = []
    for guard in guards({'parse': spec.get('parse')}):
        guard_metric = guard.get('metric', 'dps')
        if guard_metric not in METRICS:
            raise ValueError(f'Unknown parse metric {guard_metric}')
        # A guard on damage taken holds when the build takes no more than the starting build.
        # variation spreads the guard's fights evenly over seconds +- variation; a strict guard refuses any measured
        # loss, where the default refuses only a reliable one (the paired gain plus 1.96 standard errors below zero).
        guard = {'seconds': float(guard.get('seconds', 300)), 'fights': int(guard.get('fights', 1000)),
                 'tolerance_dps': float(guard.get('tolerance_dps', 0)), 'metric': guard_metric,
                 'lower_is_better': bool(guard.get('lower_is_better', guard_metric == 'dtps')),
                 **({'variation': float(guard['variation'])} if guard.get('variation') else {}),
                 **({'strict': True} if guard.get('strict') else {})}
        if not 0 < guard['seconds'] <= 3600 or not 100 <= guard['fights'] <= 20000 or guard['tolerance_dps'] < 0:
            raise ValueError('A parse guard needs 0-3600 seconds, 100-20000 fights and a nonnegative tolerance')
        if not 0 <= guard.get('variation', 0) < guard['seconds']:
            raise ValueError('A parse guard\'s variation is from 0 to less than its seconds')
        guard_list.append(guard)
    # The simulator puts the raid's debuffs on every target. In a raid the enemies you are not attacking mostly lack
    # Sunder Armor and Faerie Fire: in this share of the fights against several, all but the first go without them.
    bare = spec.get('bare_adds')
    if bare:
        bare = {'share': float(bare['share'])}
        if not 0 < bare['share'] <= 1:
            raise ValueError('bare_adds needs a share above 0 and up to 1')
    # Each replay: the boss's name, the fight's length, and for every place beside the boss the stays of the enemies that
    # stood there, [from, to, debuffed]: from and to as shares of the fight, debuffed 1 if the raid's debuffs were on it.
    replays = spec.get('replays') or []
    for r in replays:
        stays = [s for place in r['adds'] for s in place]
        if (not isinstance(r.get('name'), str) or not r['name'] or float(r['seconds']) <= 0 or len(r['adds']) > 19 or not all(r['adds'])
                or any(len(s) != 3 or not 0 <= s[0] < s[1] <= 1 or s[2] not in (0, 1) for s in stays)
                or any(a[1] > b[0] for place in r['adds'] for a, b in zip(place, place[1:]))):
            raise ValueError(f'Replay {r.get("name")}: a name, a positive length, and stays [from, to, 0 or 1] in order, within 0 to 1')
    if replays and (set(shares) != {1} or opponents or rage or metric != 'dps'):
        raise ValueError('A bank of replays scores dps, lists one target (the boss) and has no opponents or starting rages')
    mob_type = spec.get('mob_type', NEUTRAL_MOB_TYPE)
    if not re.fullmatch(r'MobType[A-Z][a-z]+', mob_type):
        raise ValueError('A bank\'s mob_type is a WoWSims MobType name, such as MobTypeUndead')
    return {'metric': metric, 'targets': {str(k): shares[k] for k in sorted(shares)}, 'duration_min': low, 'duration_max': high,
            **({'duration_bands': [list(b) for b in bands]} if bands else {}),
            **({'mob_type': mob_type} if mob_type != NEUTRAL_MOB_TYPE else {}),
            **({'bare_adds': bare} if bare else {}),
            **({'replays': [{key: r[key] for key in ('name', 'seconds', 'adds')} for r in replays]} if replays else {}),
            'unused_entry_penalty_pct': penalty, 'screen_fights': int(spec.get('screen_fights', 20)),
            **({'scale_reference': reference} if reference != 'own' else {}),
            **({'starting_rage': rage} if rage else {}),
            **({'rest_hps': rest} if rest else {}),
            **({'eat_low_point': True} if low_point else {}),
            **({'opponents': [{'name': o['name'], 'share': float(o['share']), 'target': o['target'],
                               **({'targets': o['targets']} if (spec['opponents'][i].get('targets')) else {}),
                               **{key: o[key] for key in ('duration', 'healing_hps', 'about') if o.get(key)}}
                              for i, o in enumerate(opponents)]} if opponents else {}),
            **({'defense_floor': floor} if floor else {}),
            **({'effective_health': True} if effective_health else {}),
            **({'parse': guard_list[0] if len(guard_list) == 1 else guard_list} if guard_list else {})}


# The tank settings the engine reads from a bank spec (engine/bank.go BankSpec): the defense floor, and the
# effective health factor with the reference a calibration sets.
TANK_FIELDS = ('defense_floor', 'effective_health', 'effective_health_reference')


def tank_fields(bank):
    return {key: bank[key] for key in TANK_FIELDS if (bank or {}).get(key)}


def guards(bank):
    """The bank's single-target guards: its `parse`, one guard or a list of them."""
    guard = (bank or {}).get('parse')
    if not guard:
        return []
    return list(guard) if isinstance(guard, list) else [guard]


def guard_fight(guard):
    """The guard's fights in words: "300-second" or "120- to 300-second"."""
    if not guard.get('variation'):
        return f'{guard["seconds"]:g}-second'
    return f'{guard["seconds"] - guard["variation"]:g}- to {guard["seconds"] + guard["variation"]:g}-second'


def guard_lengths(guard):
    """How long the guard's fights last, for the agents' text."""
    if not guard.get('variation'):
        return f'exactly {guard["seconds"]:g} s'
    return f'lengths spread evenly from {guard["seconds"] - guard["variation"]:g} to {guard["seconds"] + guard["variation"]:g} s'


def parse_scenarios(guard, seed, count, bank=None):
    """The parse: one target for guard['seconds'] (spread by its variation), at the request's own starting rage, under the bank's
    defense floor. The effective health factor stays out: the parse compares raw threat or damage, and scaling
    damage taken by effective health would count more health as more damage."""
    floor = {'defense_floor': bank['defense_floor']} if (bank or {}).get('defense_floor') else {}
    return {'scenarios': [{'targets': 1, 'duration': guard['seconds'], 'variation': guard.get('variation', 0), 'fights': count, 'seed': seed,
                           'scale': 1.0}], 'ablate': False, 'metric': guard.get('metric', 'dps'), **floor}


def split(count, parts):
    """count fights shared as evenly as possible among parts, the first ones taking any remainder."""
    return [count // parts + (i < count % parts) for i in range(parts)]


def shared(count, weights):
    """count fights shared among weights by largest remainders, ties to the earlier."""
    exact = [count * w / sum(weights) for w in weights]
    out = [math.floor(x) for x in exact]
    for i in sorted(range(len(weights)), key=lambda i: (-(exact[i] - out[i]), i))[:count - sum(out)]:
        out[i] += 1
    return out


def replay_scenarios(bank, seed, counts):
    """The engine's scenarios of a bank's replays, counts[i] fights of the i-th, on contiguous seeds."""
    out = []
    for replay, n in zip(bank['replays'], counts):
        if n:
            out.append({'targets': 1, 'duration': replay['seconds'], 'variation': replay['seconds'] * REPLAY_SPREAD, 'fights': n,
                        'seed': seed, 'scale': replay.get('scale', 1.0), 'name': replay['name'], 'adds': replay['adds']})
            seed += n
    return out


def replay_weights(bank):
    """Each replay's share of the fights: every boss counts the same, shared by its replays."""
    kills = collections.Counter(r['name'] for r in bank['replays'])
    return [1 / len(kills) / kills[r['name']] for r in bank['replays']]


def scenarios(bank, seed, count, ablate=True):
    """The engine's bank for `count` fights on seeds [seed, seed+count): each target count's share of the fights
    (largest remainders), contiguous seeds, its scale, and lengths drawn per fight."""
    if bank.get('replays'):
        return {'scenarios': replay_scenarios(bank, seed, shared(count, replay_weights(bank))), 'ablate': ablate,
                'screen_fights': bank.get('screen_fights', 20), 'metric': 'dps'}
    shares = {int(k): v for k, v in bank['targets'].items()}
    exact = {k: count * v for k, v in shares.items()}
    fights = {k: math.floor(x) for k, x in exact.items()}
    for k in sorted(shares, key=lambda k: (-(exact[k] - fights[k]), k))[:count - sum(fights.values())]:
        fights[k] += 1
    bands = bank.get('duration_bands') or [[bank['duration_min'], bank['duration_max'], 1.0]]
    scales = bank.get('scales') or {}
    # A bank with starting rages shares each target count's fights evenly among them; a bank with opponents shares
    # them among its opponents by their shares (largest remainders), each with its own target and scale.
    rages = bank.get('starting_rage') or [None]
    opponents = bank.get('opponents') or [None]
    bare = bank.get('bare_adds')
    out, next_seed = [], seed
    if opponents[0] and any(o.get('targets') for o in opponents):
        # Opponents with their own target counts take their share of all the fights, then share them among their
        # counts; each may also have its own lengths and healing.
        groups = []
        for o, n in zip(opponents, shared(count, [o['share'] for o in opponents])):
            counts = {int(k): v for k, v in (o.get('targets') or bank['targets']).items()}
            groups += [(k, o, m) for k, m in zip(sorted(counts), shared(n, [counts[k] for k in sorted(counts)]))]
    else:
        groups = [(k, opponent, m) for k in sorted(shares)
                  for opponent, m in zip(opponents, shared(fights[k], [o['share'] for o in opponents] if opponents[0] else [1.0]))]
    for k, opponent, m in groups:
        key = f'{k}/{opponent["name"]}' if opponent else str(k)
        spans = [(opponent['duration']['min'], opponent['duration']['max'], 1.0)] if opponent and opponent.get('duration') else bands
        healing = (opponent or {}).get('healing_hps')
        healing = healing.get(str(k)) if isinstance(healing, dict) else healing
        adds = zip((False, True), shared(m, [1 - bare['share'], bare['share']])) if bare and k > 1 else ((False, m),)
        for without, a in adds:
            for rage, r in zip(rages, split(a, len(rages))):
                for (low, high, _), n in zip(spans, shared(r, [b[2] for b in spans])):
                    if n:
                        out.append({'targets': k, 'duration': (low + high) / 2, 'variation': (high - low) / 2, 'fights': n,
                                    'seed': next_seed, 'scale': scales.get(key, 1.0),
                                    **({'bare': True} if without else {}),
                                    **({'starting_rage': rage} if rage is not None else {}),
                                    **({'target': opponent['target']} if opponent else {}),
                                    **({'healing_hps': healing} if healing is not None else {})})
                        next_seed += n
    return {'scenarios': out, 'ablate': ablate, 'screen_fights': bank.get('screen_fights', 20), 'metric': bank.get('metric', 'dps'),
            **({'levelling': bank['levelling']} if bank.get('levelling') else {}),
            **({'rest_hps': bank['rest_hps']} if bank.get('rest_hps') else {}),
            **({'eat_low_point': True} if bank.get('eat_low_point') else {}), **tank_fields(bank)}


def run(binary, request, spec, threads, policy=None, results=None, folder=None):
    """Run the engine's bank command and return its output."""
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        scratch = Path(scratch)
        (scratch / 'request.json').write_text(json.dumps(request))
        (scratch / 'bank.json').write_text(json.dumps(spec))
        command = [str(binary), 'bank', '--request', str(scratch / 'request.json'), '--bank', str(scratch / 'bank.json'),
                   '--output', str(scratch / 'out.json'), '--threads', str(threads)]
        if policy:
            command += ['--policy', str(policy)]
        if results:
            command += ['--results', str(results)]
        process = subprocess.run(command, capture_output=True, text=True, timeout=1800)
        try:
            output = json.loads((scratch / 'out.json').read_text())
        except (OSError, ValueError):
            output = {}
    if process.returncode:
        if output.get('legality'):
            raise ValueError('Not a legal character: ' + '; '.join(output['legality']))
        raise ValueError('Bank simulation failed: ' + process.stderr[-3000:])
    return output


def run_batch(binary, requests, spec, threads, policy=None, values=False, folder=None):
    """Run the engine's batch command: every request on the same fights in one process. Returns a score a request:
    {"dps", "scenarios": [{"targets", "scale", "mean_dps"}]}, with each scenario's "dps_values" when values is true, or
    {"error"} for a request that is not legal under the policy or does not simulate."""
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        scratch = Path(scratch)
        with (scratch / 'requests.jsonl').open('w') as lines:
            for request in requests:
                lines.write(json.dumps(request) + '\n')
        (scratch / 'bank.json').write_text(json.dumps({**spec, 'ablate': False}))
        command = [str(binary), 'batch', '--requests', str(scratch / 'requests.jsonl'), '--bank', str(scratch / 'bank.json'),
                   '--output', str(scratch / 'out.jsonl'), '--threads', str(threads)]
        if policy:
            command += ['--policy', str(policy)]
        if values:
            command += ['--values']
        process = subprocess.run(command, capture_output=True, text=True)
        if process.returncode:
            raise ValueError('Batch simulation failed: ' + process.stderr[-3000:])
        return [json.loads(line) for line in (scratch / 'out.jsonl').read_text().splitlines()]


# The creature type of a bank's target unless the bank names one. Upstream's Raid Target is Mechanical, which hands
# gear with a bonus against Mechanical targets (Counterattack Lodestone) a bonus most bosses do not give it.
NEUTRAL_MOB_TYPE = 'MobTypeUnknown'


def bank_encounter(request, bank):
    """The request with one target of the bank's creature type (none by default) and the bank's length range, as the
    run's base request."""
    request = copy.deepcopy(request)
    request['encounter']['targets'] = request['encounter']['targets'][:1]
    request['encounter']['targets'][0]['mobType'] = bank.get('mob_type', NEUTRAL_MOB_TYPE)
    request['encounter']['duration'] = (bank['duration_min'] + bank['duration_max']) / 2
    request['encounter']['durationVariation'] = (bank['duration_max'] - bank['duration_min']) / 2
    return request


def calibrate(binary, request, bank, threads, fights=5000):
    """Measure the request's mean score at each target count on a calibration bank and set the scales.

    With `scale_reference: even_share` (tps_min), a count's reference is the starting build's threat per second
    over all its targets divided by their number: what each target would get if the build spread its threat
    evenly, rather than the starting build's own least-threatened target.

    Returns the bank with `reference_dps` and `scales`, and the engine output (with the unused entries)."""
    if bank.get('replays'):
        bare = {**bank, 'replays': [{k: v for k, v in r.items() if k != 'scale'} for r in bank['replays']]}
        each = max(200, fights * 5 // len(bank['replays']))
        output = run(binary, request, {**scenarios(bare, 0, len(bank['replays'])),
                                       'scenarios': replay_scenarios(bare, CALIBRATION_SEED, [each] * len(bank['replays']))}, threads)
        measured = [row['mean_dps'] for row in output['scenarios']]
        base = sum(w * v for w, v in zip(replay_weights(bank), measured))
        reference = {}
        for r, w, v in zip(bank['replays'], replay_weights(bank), measured):
            reference[r['name']] = reference.get(r['name'], 0) + w * v * len({x['name'] for x in bank['replays']})
        return {**bank, 'replays': [{**r, 'scale': base / v} for r, v in zip(bank['replays'], measured)], 'reference_dps': reference, 'scales': {},
                'calibration_seed': CALIBRATION_SEED, 'calibration_fights': each}, output
    counts = sorted(int(k) for k in bank['targets'])
    even = {**bank, 'targets': {str(k): 1 / len(counts) for k in counts}, 'scales': {}}
    keys = len(counts)
    if any(o.get('targets') for o in bank.get('opponents') or []):
        # Every opponent and target count gets the same calibration fights.
        keys = sum(len(o.get('targets') or bank['targets']) for o in bank['opponents'])
        even['opponents'] = [{**o, 'share': len(o.get('targets') or bank['targets']) / keys,
                              'targets': {k: 1 / len(o.get('targets') or bank['targets']) for k in (o.get('targets') or bank['targets'])}}
                             for o in bank['opponents']]
    # The starting build's own effective health becomes the reference, so its factor is 1.
    even.pop('effective_health_reference', None)
    spec = scenarios(even, CALIBRATION_SEED, fights * keys)
    output = run(binary, request, spec, threads)
    tank = {'effective_health_reference': output['tank']['effective_health']} if bank.get('effective_health') else {}
    measured = output
    if bank.get('scale_reference') == 'even_share':
        measured = run(binary, request, {**spec, 'ablate': False, 'metric': 'tps'}, threads)
    totals = {}
    for row in measured['scenarios']:
        key = f"{row['targets']}/{row['opponent']}" if row.get('opponent') else str(row['targets'])
        total = totals.setdefault(key, [0.0, 0])
        share = 1 / row['targets'] if bank.get('scale_reference') == 'even_share' else 1
        total[0] += row['mean_dps'] * share * row['fights']; total[1] += row['fights']
    reference = {k: value / n for k, (value, n) in totals.items()}
    # With opponents each one, at each of its target counts, is scaled to their share-weighted average, so each
    # weighs by its share of fights.
    base = (sum(o['share'] * share * reference[f"{k}/{o['name']}"] for o in bank['opponents']
                for k, share in (o.get('targets') or {'1': 1.0}).items()) if bank.get('opponents')
            else reference[str(counts[0])])
    scales = {k: base / value for k, value in reference.items()}
    return {**bank, **tank, 'reference_dps': reference, 'scales': scales, 'calibration_seed': CALIBRATION_SEED,
            'calibration_fights': fights}, output


def without(rotation, refs):
    """A copy of the rotation without the entries the engine reported (its `ref` objects)."""
    rotation = copy.deepcopy(rotation)
    drop = set()
    for ref in refs:
        if ref['kind'] == 'prepull':
            item = rotation['prepullActions'][ref['index']]
        elif ref['kind'] == 'priority':
            item = rotation['priorityList'][ref['index']]
        else:
            item = rotation['groups'][ref['group']]['actions'][ref['index']]
        node = item
        if ref.get('sub'):
            node = item['action']
            for j in ref['sub']:
                node = sequence_actions(node)[j]
        drop.add(id(node))

    def prune(action):
        if not isinstance(action, dict):
            return
        for key in ('sequence', 'strictSequence'):
            if isinstance(action.get(key), dict):
                kept = [child for child in action[key].get('actions', []) if id(child) not in drop]
                for child in kept:
                    prune(child)
                action[key]['actions'] = kept

    def keep(items):
        kept = [item for item in items if id(item) not in drop]
        for item in kept:
            prune(item.get('action'))
        return kept

    rotation['prepullActions'] = keep(rotation.get('prepullActions', []))
    rotation['priorityList'] = keep(rotation.get('priorityList', []))
    for group in rotation.get('groups', []):
        group['actions'] = keep(group.get('actions', []))
    # A group left empty and no longer referenced is dropped with its entries.
    text = json.dumps({key: rotation.get(key) for key in ('prepullActions', 'priorityList', 'groups', 'valueVariables')})
    rotation['groups'] = [group for group in rotation.get('groups', []) if group.get('actions')
                          or f'"groupName": {json.dumps(group.get("name"))}' in text]
    if not rotation['groups']:
        rotation.pop('groups')
    return rotation


def sequence_actions(action):
    for key in ('sequence', 'strictSequence'):
        if isinstance(action.get(key), dict):
            return action[key].get('actions', [])
    return []


def breakdown(candidate, baseline):
    """Paired differences by target count and by length band, from two results of the same bank.

    Differences are in raw DPS (before scaling and the unused-entry penalty)."""
    targets, bands, rages, opponents, adds, bosses = {}, {}, {}, {}, {}, {}
    for mine, theirs in zip(candidate['scenarios'], baseline['scenarios']):
        diff = [a - b for a, b in zip(mine['dps_values'], theirs['dps_values'])]
        group = targets.setdefault(mine['targets'], {'diff': [], 'dps': 0.0})
        group['diff'] += diff; group['dps'] += mine['mean_dps'] * mine['fights']
        if mine.get('opponent'):
            group = opponents.setdefault(mine['opponent'], {'diff': [], 'dps': 0.0})
            group['diff'] += diff; group['dps'] += mine['mean_dps'] * mine['fights']
        if mine.get('name'):
            group = bosses.setdefault(mine['name'], {'diff': [], 'dps': 0.0})
            group['diff'] += diff; group['dps'] += mine['mean_dps'] * mine['fights']
        if mine['targets'] > 1:
            adds.setdefault(bool(mine.get('bare')), []).extend(diff)
        if mine.get('starting_rage') is not None:
            rages.setdefault(mine['starting_rage'], []).extend(diff)
        for d, seconds in zip(diff, mine['durations']):
            bands.setdefault(band(seconds), []).append(d)
    rows = [{'targets': k, 'fights': len(g['diff']), 'dps': round(g['dps'] / len(g['diff']), 2),
             'gain': round(sum(g['diff']) / len(g['diff']), 2)} for k, g in sorted(targets.items())]
    upper = lambda low: next((b for b in BANDS if b > low), low + 60)
    lengths = [{'seconds': f'{low}-{upper(low)}', 'fights': len(values), 'gain': round(sum(values) / len(values), 2)}
               for low, values in sorted(bands.items())]
    if bosses:
        return {'by_boss': [{'boss': name, 'fights': len(g['diff']), 'dps': round(g['dps'] / len(g['diff'])), 'gain': round(sum(g['diff']) / len(g['diff']), 1)}
                            for name, g in sorted(bosses.items())]}
    result = {'by_targets': rows, 'by_length': lengths}
    if True in adds:
        result['by_adds'] = [{'adds': 'bare' if bare else 'debuffed', 'fights': len(values), 'gain': round(sum(values) / len(values), 2)}
                             for bare, values in sorted(adds.items())]
    if opponents:
        result['by_opponent'] = [{'opponent': name, 'fights': len(g['diff']), 'dps': round(g['dps'] / len(g['diff']), 2),
                                  'gain': round(sum(g['diff']) / len(g['diff']), 2)} for name, g in opponents.items()]
    if rages:
        result['by_starting_rage'] = [{'rage': rage, 'fights': len(values), 'gain': round(sum(values) / len(values), 2)}
                                      for rage, values in sorted(rages.items())]
    return result


def describe(bank, fights):
    """The bank's rules in one paragraph, for tasks and READMEs."""
    shares = {int(k): v for k, v in bank['targets'].items()}
    multi = sorted(k for k in shares if k > 1)
    parts = [f'{share_text(shares[1])} of fights have one target'] if 1 in shares else []
    if multi:
        same = len({round(shares[k], 9) for k in multi}) == 1
        if same:
            parts.append(f'{", ".join(str(k) for k in multi[:-1])} or {multi[-1]} targets {share_text(shares[multi[0]])} each'
                         if len(multi) > 1 else f'{multi[0]} targets {share_text(shares[multi[0]])}')
        else:
            parts += [f'{k} targets {share_text(shares[k])}' for k in multi]
    label, meaning = METRICS[bank.get('metric', 'dps')]
    if bank.get('replays'):
        names = sorted({r['name'] for r in bank['replays']})
        seconds = sorted(r['seconds'] for r in bank['replays'])
        time = collections.Counter()
        for r, w in zip(bank['replays'], replay_weights(bank)):
            for i in range(200):
                time[1 + sum(s[0] <= i / 200 < s[1] for place in r['adds'] for s in place)] += w / 200
        text = (f'Every score covers {fights:,} fights, replays of {len(bank["replays"])} logged kills of {len(names)} raid bosses '
                f'({", ".join(names)}), every boss with the same share. A replay lasts as long as the kill did, give or take '
                f'{100 * REPLAY_SPREAD:g}% ({seconds[0]:g} to {seconds[-1]:g} s, half of them under {seconds[len(seconds) // 2]:g} s). The boss stands there '
                'all the time. The other enemies come and go at the moments they came into the reach of the player who logged it and '
                'left it or died, each moment shifted at random by up to 2 s, so no rotation can learn the seconds. Most of them stay 5 to 30 s, '
                'others, such as a second boss, for most of the fight. '
                + f'One enemy is in reach {share_text(round(time[1], 2))} of the time, two {share_text(round(time[2], 2))}, three '
                f'{share_text(round(time[3], 2))}, four or more {share_text(round(sum(v for k, v in time.items() if k > 3), 2))}. Enemies beside the boss lack the raid\'s debuffs '
                '(their armor is 2,755 higher), except a few second bosses; all are of level 63 and no creature type. An enemy that '
                'leaves takes its debuffs, such as your Rend, with it, and the next one comes without any. The number of targets in a condition is the number in reach at '
                'that moment. A condition on how long an enemy will still live is refused: the player cannot know it. '
                f'A fight scores its {label} ({meaning}) relative to the starting build\'s average in that replay, scaled to its average over '
                'all bosses, so every boss weighs the same. Scores list the gains by_boss.')
    elif bank.get('levelling'):
        pace = bank['levelling']
        text = (f'Every score covers {fights:,} fights. Each fight is one pull of identical mobs: {"; ".join(parts)}. It '
                'lasts from your first pre-pull action until the mobs\' pooled health is gone: time spent before the pull '
                f'counts. A fight scores its {label}: the mobs\' health divided by the pull\'s whole time, which is the fight, '
                f'a fixed {pace["travel_seconds"]:g} s walk to the next pull and eating back the damage you took at '
                f'{pace["rest_hps"]:g} health per second. It counts relative to the starting build\'s average at its mob '
                f'count, scaled to single-target {label}, so each mob count weighs by its share of fights.')
    elif bank.get('metric') == 'clear':
        kind = bank.get('mob_type', NEUTRAL_MOB_TYPE).removeprefix('MobType')
        text = (f'Every score covers {fights:,} fights. Each fight is one pull of identical mobs ({kind}), all attacking you: '
                f'{"; ".join(parts)}. '
                'Each mob dies when it has taken its health in damage, and the pull is over when the last one dies. A fight scores '
                f'its {label}: the damage that went into the mobs\' health (overkill left out) divided by the pull\'s time plus '
                + (f'the time to eat back, at {bank["rest_hps"]:g} health per second, the most health you were missing at any point '
                   'in the pull, so health kept through the pull counts even if you heal back to full by its end. '
                   if bank.get('eat_low_point') else f'the time to eat back the health you lost at {bank["rest_hps"]:g} health per second. ')
                + 'Your health starts each pull '
                'full: damage taken and health costs (such as Reckless Swings\') come off it, and your own healing goes back on up '
                'to full, so healing at full health is lost. A pull in which your health reaches 0 would have killed you and '
                'scores 0. Each pull lasts '
                f'at most {bank["duration_min"]:g}–{bank["duration_max"]:g} seconds; one not cleared by then scores the damage '
                'dealt so far over that time and the rest. Execute is never usable: the simulator\'s execute phase follows the '
                'fight\'s length, not the mobs\' health.')
    else:
        kind = bank.get('mob_type', NEUTRAL_MOB_TYPE).removeprefix('MobType')
        kind = 'of no creature type, so bonuses against a creature type (Undead, Mechanical and the like) never apply'             if kind == 'Unknown' else f'of creature type {kind}'
        lengths = (f'a random {bank["duration_min"]:g}–{bank["duration_max"]:g} seconds (uniform)' if not bank.get('duration_bands')
                   else 'a random length, uniform within one of these ranges with its share of the fights: '
                   + ', '.join(f'{a:g}–{b:g} s {100 * s:.3g}%' for a, b, s in bank['duration_bands']) + ',')
        text = (f'Every score covers {fights:,} fights. Each fight lasts {lengths} '
                f'against a random number of identical targets {kind}: {"; ".join(parts)}. A fight scores its {label} '
                f'({meaning}) relative to the starting build\'s average {label} at its target count, scaled to '
                f'{"single-target " + label if "1" in bank["targets"] else f"its {label} against " + min(bank["targets"], key=int) + " targets"}, '
                'so each target count weighs by its share of fights.')
        if bank.get('bare_adds'):
            text += (f' The raid keeps its armor debuffs on the first target in every fight. In {share_text(bank["bare_adds"]["share"])} '
                     'of the fights against two or more, the other targets go without Sunder Armor, Expose Armor and Faerie Fire '
                     '(2,755 more armor), as raid logs show, and a warrior\'s own Sunder Armor stacks on them; in the rest every '
                     'target has them all, and his Sunder Armor does nothing. Scores list both kinds under by_adds, bare and debuffed.')
    if any(o.get('targets') for o in bank.get('opponents') or []):
        def situation(o):
            counts = sorted(int(k) for k in o['targets'])
            same = len({round(v, 9) for v in o['targets'].values()}) == 1
            many = (f'{counts[0]} target' + ('s' if counts[0] > 1 else '') if len(counts) == 1 else
                    f'{counts[0]} to {counts[-1]} targets' + (' in equal shares' if same else ''))
            span = o.get('duration') or {'min': bank['duration_min'], 'max': bank['duration_max']}
            hps = o.get('healing_hps')
            heal = ('' if hps is None else f', healed at {hps:g} health per second' if not isinstance(hps, dict) else
                    ', healed at ' + ', '.join(f'{v:g}' for v in hps.values()) + ' health per second at '
                    + ', '.join(hps) + ' targets')
            return (f"{o['name']} {share_text(o['share'])}: {many}, fights of {span['min']:g}–{span['max']:g} s (uniform){heal}"
                    + (f" ({o['about']})" if o.get('about') else ''))
        text = (f'Every score covers {fights:,} fights. Each fight is one of these situations, in these shares of the fights, '
                f'against identical targets {kind}: ' + '; '.join(situation(o) for o in bank['opponents'])
                + f'. A fight scores its {label} ({meaning}) relative to the starting build\'s average {label} in its situation '
                'at its target count, so each situation and target count weighs by its share of fights; scores list '
                'by_opponent gains.')
    elif bank.get('opponents'):
        text += (' Each fight is against one of these opponents, in these shares of the fights: '
                 + '; '.join(f"{o['name']} {share_text(o['share'])}" + (f" ({o['about']})" if o.get('about') else '')
                             for o in bank['opponents'])
                 + f'. Each opponent\'s {label} is scaled by the starting build\'s average against it, so each weighs by its '
                 'share of fights; scores list by_opponent gains.')
    if label != 'DPS':
        text += f' Every score, gain and field named dps in this round is {label}.'
    if bank.get('effective_health'):
        text += (f' Each fight\'s {label} is then multiplied by your effective health divided by the starting build\'s, so one '
                 f'percent more effective health counts the same as one percent more {label}. Effective health is the '
                 'physical damage you can take from full health: your health divided by the share of a hit your armor lets '
                 'through against a level-63 boss (armor / (armor + 5755), capped at 75%), read from the character sheet '
                 'before combat (gear, talents, buffs and consumables). Stamina and armor raise it; dodge, parry and block do '
                 'not. With an item swap set it is the lower of the two sets\'.')
    if bank.get('defense_floor'):
        text += (f' Every gear set you can wear (your equipment and, with item swapping, your equipment with the swap set\'s '
                 f'items in place) must reach {bank["defense_floor"]:g} defense skill on the character sheet; a build below '
                 'it is refused as not legal.')
    if bank.get('scale_reference') == 'even_share':
        text += (' At two or more targets the scale compares the least-threatened target with an even share of the starting '
                 'build\'s threat: its threat per second over all the targets divided by their number.')
    for guard in guards(bank):
        guard_label, guard_meaning = METRICS[guard.get('metric', 'dps')]
        if guard.get('lower_is_better'):
            rule = ('if it takes more at all (its paired reduction in damage taken is below ' if guard.get('strict') else
                    'if it reliably takes more (its paired reduction in damage taken plus 1.96 standard errors is below ')
            text += (f' A build must also take no more damage than the starting build on the {guard_fight(guard)} '
                     f'single-target fight (one target, {guard_lengths(guard)}, the starting build\'s starting rage): when a '
                     f'score would become your best, the build\'s {guard_label} ({guard_meaning}) is measured there over '
                     f'{guard["fights"]:,} fights paired with the starting build, and {rule}'
                     f'{-guard["tolerance_dps"] if guard["tolerance_dps"] else 0:g} {guard_label}) it is not promoted.')
        else:
            rule = ('if it is lower at all (its paired gain is below ' if guard.get('strict') else
                    'if it is reliably worse (its paired gain plus 1.96 standard errors is below ')
            text += (f' A build must also hold its own on the {guard_fight(guard)} single-target fight (one target, '
                     f'{guard_lengths(guard)}, the starting build\'s starting rage) in {guard_label} ({guard_meaning}): when a score '
                     f'would become your best, the build is also scored there over {guard["fights"]:,} fights paired with the '
                     f'starting build, and {rule}'
                     f'{-guard["tolerance_dps"] if guard["tolerance_dps"] else 0:g} {guard_label}) it is not promoted.')
    if len(guards(bank)) == 1:
        text += (' Each such score reports parse_dps (the build\'s value there), parse_gain (its paired improvement, the '
                 'starting build\'s value minus its own for damage taken) and parse_standard_error.')
    elif guards(bank):
        text += (' Each such score lists these checks under guards, in this order, each with its metric, parse_dps (the '
                 'build\'s value there), parse_gain (its paired improvement, the starting build\'s value minus its own for '
                 'damage taken) and parse_standard_error.')
    if bank.get('starting_rage'):
        values = bank['starting_rage']
        if len(values) == 1:
            text += f' The warrior starts each fight with {values[0]:g} rage.'
        else:
            text += (f' The warrior starts each fight with {", ".join(f"{v:g}" for v in values[:-1])} or {values[-1]:g} rage, '
                     'in equal shares of each target count\'s fights.')
    if bank.get('unused_entry_penalty_pct'):
        text += (f' Every APL entry (a priority-list item, a pre-pull action, a group\'s item or a step of a sequence) whose '
                 'removal changes nothing in any fight of the bank, hidden entries included, costs '
                 f'{bank["unused_entry_penalty_pct"]:g}% of the score; each score lists them.')
    return text


def share_text(value):
    return f'{100 * value:g}%'
