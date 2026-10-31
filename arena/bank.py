"""Fight banks of random lengths and target counts, and the APL entries that change nothing in them.

A bank spec (profiles/banks/general.json) gives the range of fight lengths, the share of fights at each
target count and the penalty for each unused APL entry. A run's bank also carries a scale per target count,
the starting build's single-target DPS divided by its DPS at that count, measured once when a lineage
starts; a fight's score is its DPS times its count's scale, so every target count weighs by its share of
fights and the starting build scores its single-target DPS.

The engine's `bank` command runs the scenarios and removes each APL entry in turn to find the ones that
leave every fight unchanged (see engine/bank.go).
"""
import copy
import json
import math
import subprocess
import tempfile
from pathlib import Path

# Each length band reported to agents, in seconds.
# Fight-length bands for the breakdown, in seconds: short fights get narrow bands, where openers decide them.
BANDS = (0, 10, 30, 60, 120, 180, 240, 300, 360, 420)
CALIBRATION_SEED = 7000000000


def load_spec(path):
    """Read and check a bank spec."""
    spec = json.loads(Path(path).read_text())
    shares = {int(k): float(v) for k, v in spec['targets'].items()}
    low, high = float(spec['duration']['min']), float(spec['duration']['max'])
    if not shares or any(k < 1 or k > 20 or v <= 0 for k, v in shares.items()) or abs(sum(shares.values()) - 1) > 1e-9:
        raise ValueError('Bank target shares must be positive, for 1-20 targets, and sum to 1')
    if 1 not in shares:
        raise ValueError('A bank needs single-target fights: they set the scale')
    if not 0 < low < high:
        raise ValueError('Bank lengths need 0 < min < max')
    penalty = float(spec.get('unused_entry_penalty_pct', 0))
    if not 0 <= penalty < 10:
        raise ValueError('The unused-entry penalty is a percentage below 10')
    rage = [float(v) for v in spec.get('starting_rage') or []]
    if any(not 0 <= v <= 100 for v in rage) or len(set(rage)) != len(rage):
        raise ValueError('Bank starting rages are distinct values from 0 to 100')
    guard = spec.get('parse')
    if guard is not None:
        guard = {'seconds': float(guard.get('seconds', 300)), 'fights': int(guard.get('fights', 1000)),
                 'tolerance_dps': float(guard.get('tolerance_dps', 0))}
        if not 0 < guard['seconds'] <= 3600 or not 100 <= guard['fights'] <= 20000 or guard['tolerance_dps'] < 0:
            raise ValueError('A parse guard needs 0-3600 seconds, 100-20000 fights and a nonnegative tolerance')
    return {'targets': {str(k): shares[k] for k in sorted(shares)}, 'duration_min': low, 'duration_max': high,
            'unused_entry_penalty_pct': penalty, 'screen_fights': int(spec.get('screen_fights', 20)),
            **({'starting_rage': rage} if rage else {}), **({'parse': guard} if guard else {})}


def parse_scenarios(guard, seed, count):
    """The parse: one target for exactly guard['seconds'], at the request's own starting rage."""
    return {'scenarios': [{'targets': 1, 'duration': guard['seconds'], 'variation': 0, 'fights': count, 'seed': seed,
                           'scale': 1.0}], 'ablate': False}


def split(count, parts):
    """count fights shared as evenly as possible among parts, the first ones taking any remainder."""
    return [count // parts + (i < count % parts) for i in range(parts)]


def scenarios(bank, seed, count, ablate=True):
    """The engine's bank for `count` fights on seeds [seed, seed+count): each target count's share of the fights
    (largest remainders), contiguous seeds, its scale, and lengths drawn per fight."""
    shares = {int(k): v for k, v in bank['targets'].items()}
    exact = {k: count * v for k, v in shares.items()}
    fights = {k: math.floor(x) for k, x in exact.items()}
    for k in sorted(shares, key=lambda k: (-(exact[k] - fights[k]), k))[:count - sum(fights.values())]:
        fights[k] += 1
    middle = (bank['duration_min'] + bank['duration_max']) / 2
    spread = (bank['duration_max'] - bank['duration_min']) / 2
    scales = {int(k): v for k, v in (bank.get('scales') or {}).items()}
    # A bank with starting rages shares each target count's fights evenly among them.
    rages = bank.get('starting_rage') or [None]
    out, next_seed = [], seed
    for k in sorted(shares):
        for rage, n in zip(rages, split(fights[k], len(rages))):
            if n:
                out.append({'targets': k, 'duration': middle, 'variation': spread, 'fights': n, 'seed': next_seed,
                            'scale': scales.get(k, 1.0), **({'starting_rage': rage} if rage is not None else {})})
                next_seed += n
    return {'scenarios': out, 'ablate': ablate, 'screen_fights': bank.get('screen_fights', 20)}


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


def bank_encounter(request, bank):
    """The request with one target and the bank's length range, as the run's base request."""
    request = copy.deepcopy(request)
    request['encounter']['targets'] = request['encounter']['targets'][:1]
    request['encounter']['duration'] = (bank['duration_min'] + bank['duration_max']) / 2
    request['encounter']['durationVariation'] = (bank['duration_max'] - bank['duration_min']) / 2
    return request


def calibrate(binary, request, bank, threads, fights=5000):
    """Measure the request's mean DPS at each target count on a calibration bank and set the scales.

    Returns the bank with `reference_dps` and `scales`, and the engine output (with the unused entries)."""
    counts = sorted(int(k) for k in bank['targets'])
    even = {**bank, 'targets': {str(k): 1 / len(counts) for k in counts}, 'scales': {}}
    output = run(binary, request, scenarios(even, CALIBRATION_SEED, fights * len(counts)), threads)
    totals = {}
    for row in output['scenarios']:
        total = totals.setdefault(str(row['targets']), [0.0, 0])
        total[0] += row['mean_dps'] * row['fights']; total[1] += row['fights']
    reference = {k: value / n for k, (value, n) in totals.items()}
    scales = {k: reference['1'] / value for k, value in reference.items()}
    return {**bank, 'reference_dps': reference, 'scales': scales, 'calibration_seed': CALIBRATION_SEED,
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
    targets, bands, rages = {}, {}, {}
    for mine, theirs in zip(candidate['scenarios'], baseline['scenarios']):
        diff = [a - b for a, b in zip(mine['dps_values'], theirs['dps_values'])]
        group = targets.setdefault(mine['targets'], {'diff': [], 'dps': 0.0})
        group['diff'] += diff; group['dps'] += mine['mean_dps'] * mine['fights']
        if mine.get('starting_rage') is not None:
            rages.setdefault(mine['starting_rage'], []).extend(diff)
        for d, seconds in zip(diff, mine['durations']):
            low = max(b for b in BANDS if b <= max(seconds, 0))
            bands.setdefault(low, []).append(d)
    rows = [{'targets': k, 'fights': len(g['diff']), 'dps': round(g['dps'] / len(g['diff']), 2),
             'gain': round(sum(g['diff']) / len(g['diff']), 2)} for k, g in sorted(targets.items())]
    upper = lambda low: next((b for b in BANDS if b > low), low + 60)
    lengths = [{'seconds': f'{low}-{upper(low)}', 'fights': len(values), 'gain': round(sum(values) / len(values), 2)}
               for low, values in sorted(bands.items())]
    result = {'by_targets': rows, 'by_length': lengths}
    if rages:
        result['by_starting_rage'] = [{'rage': rage, 'fights': len(values), 'gain': round(sum(values) / len(values), 2)}
                                      for rage, values in sorted(rages.items())]
    return result


def describe(bank, fights):
    """The bank's rules in one paragraph, for tasks and READMEs."""
    shares = {int(k): v for k, v in bank['targets'].items()}
    multi = sorted(k for k in shares if k > 1)
    parts = [f'{share_text(shares[1])} of fights have one target']
    if multi:
        same = len({round(shares[k], 9) for k in multi}) == 1
        if same:
            parts.append(f'{", ".join(str(k) for k in multi[:-1])} or {multi[-1]} targets {share_text(shares[multi[0]])} each'
                         if len(multi) > 1 else f'{multi[0]} targets {share_text(shares[multi[0]])}')
        else:
            parts += [f'{k} targets {share_text(shares[k])}' for k in multi]
    text = (f'Every score covers {fights:,} fights. Each fight lasts a random {bank["duration_min"]:g}–{bank["duration_max"]:g} '
            f'seconds (uniform) against a random number of identical targets: {"; ".join(parts)}. A fight scores its DPS '
            'relative to the starting build\'s average DPS at its target count, scaled to single-target DPS, so each target '
            'count weighs by its share of fights.')
    if bank.get('parse'):
        guard = bank['parse']
        text += (f' A build must also hold its own on the {guard["seconds"]:g}-second single-target parse (one target, exactly '
                 f'{guard["seconds"]:g} s, the starting build\'s starting rage): when a score would become your best, the build is '
                 f'also scored there over {guard["fights"]:,} fights paired with the starting build, and if it is reliably worse '
                 '(its paired gain plus 1.96 standard errors is below '
                 f'{-guard["tolerance_dps"] if guard["tolerance_dps"] else 0:g} DPS) it is not promoted. Each such score reports parse_gain and parse_standard_error.')
    if bank.get('starting_rage'):
        values = bank['starting_rage']
        text += (f' The warrior starts each fight with {", ".join(f"{v:g}" for v in values[:-1])} or {values[-1]:g} rage, '
                 'in equal shares of each target count\'s fights.')
    if bank.get('unused_entry_penalty_pct'):
        text += (f' Every APL entry (a priority-list item, a pre-pull action, a group\'s item or a step of a sequence) whose '
                 'removal changes nothing in any fight of the bank, hidden entries included, costs '
                 f'{bank["unused_entry_penalty_pct"]:g}% of the score; each score lists them.')
    return text


def share_text(value):
    return f'{100 * value:g}%'
