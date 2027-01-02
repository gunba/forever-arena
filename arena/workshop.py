"""A workshop for one search workspace: write conditions as text, try many builds at once on private fights, and see
where a build's damage, rage and global cooldowns go. Each workspace has a lab.py that sets it up for that workspace:

    from lab import *
    c = load('candidate.json')
    c['rotation']['priorityList'].insert(0, cast('Bloodthirst', 'rage >= 30 and (cd(Whirlwind) > 1s or targets == 1)'))
    print(compare({'bloodthirst first': c}, targets=[1, 3, 8], fights=1000))
    print(breakdown(c, targets=1))

compare() runs builds together in one engine process on fights of their own, outside the scoring queue, paired with the
starting build. Its scores are not recorded: ./sim score is what counts. Every function takes candidates as dicts
(partial ones too: a field left out keeps the starting value)."""
import ast, copy, json, os, random, re, statistics, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arena, bank as banks, candidate as candidates

WORKSPACE = Path.cwd()  # lab.py sets its own folder
THREADS = 3

# Spells and auras by the names conditions use. Any other is written spell(ID), spell(ID, TAG) or item(ID).
SPELLS = {
    'Bloodthirst': 23894, 'MortalStrike': 21553, 'Whirlwind': (1680, 14), 'Slam': 11605, 'Overpower': 11585, 'Execute': 20662,
    'Rend': 11574, 'HeroicStrike': (11567, 1), 'Cleave': (20569, 1), 'Hamstring': 7373, 'Pummel': 6554,
    'SpearingStrike': 1310222, 'SweepingStrikes': 12723, 'RecklessSwings': 1329555, 'DeathWish': 12328, 'Recklessness': 1719,
    'Bloodrage': 2687, 'BerserkerRage': 18499, 'BattleStance': 2457, 'BerserkerStance': 2458, 'DefensiveStance': 71,
    'ThunderClap': 11581, 'SunderArmor': 11597, 'BattleShout': 11551, 'DemoralizingShout': 11556, 'ShieldSlam': 23925,
    'Revenge': 11601, 'ShieldBlock': 2565, 'Charge': 11578, 'Intercept': 20617, 'Retaliation': 20230, 'Skysight': 1259686,
    # auras only
    'OverpowerReady': 1282733, 'Flurry': 12966, 'WindfuryTotem': (10612, -1), 'RevengeReady': 5302}
VALUES = {'targets': {'numberTargets': {}}, 'rage': {'currentRage': {}}, 'gcd': {'gcdTimeToReady': {}}, 'time': {'currentTime': {}},
          'left': {'remainingTime': {}}, 'mh': {'autoTimeToNext': {'autoType': 'MainHandAuto'}},
          'oh': {'autoTimeToNext': {'autoType': 'OffHandAuto'}}, 'execute': {'isExecutePhase': {'threshold': 'E20'}},
          'energy': {'currentEnergy': {}}, 'combo': {'currentComboPoints': {}}, 'mana': {'currentManaPercent': {}}}
CALLS = {'cd': ('spellTimeToReady', 'spellId'), 'ready': ('spellIsReady', 'spellId'), 'can': ('spellCanCast', 'spellId'),
         'known': ('spellIsKnown', 'spellId'), 'up': ('auraIsActive', 'auraId'), 'down': ('auraIsInactive', 'auraId'),
         'buff': ('auraRemainingTime', 'auraId'), 'stacks': ('auraNumStacks', 'auraId'), 'icd': ('auraInternalCooldown', 'auraId'),
         'dot': ('dotRemainingTime', 'spellId'), 'doton': ('dotIsActive', 'spellId'), 'dotlow': ('dotLowestRemainingTime', 'spellId')}
OPERATORS = {ast.Lt: 'OpLt', ast.Gt: 'OpGt', ast.LtE: 'OpLe', ast.GtE: 'OpGe', ast.Eq: 'OpEq', ast.NotEq: 'OpNe',
             ast.Add: 'OpAdd', ast.Sub: 'OpSub', ast.Mult: 'OpMul', ast.Div: 'OpDiv'}


def spell(name):
    """The spell id message of a name in SPELLS, an id, an (id, tag) pair or a message."""
    if isinstance(name, dict):
        return name
    known = SPELLS[name] if isinstance(name, str) else name
    return {'spellId': known[0], 'tag': known[1]} if isinstance(known, tuple) else {'spellId': known}


def E(text):
    """An APL value from text: and, or, not, comparisons, + - * /, min(..), max(..), times like 1.5s, and
      rage targets time left (time left in the fight) gcd (time to its end) mh oh (time to the next swing) execute (below 20%)
      cd(X) ready(X) can(X) known(X) for spells, up(X) down(X) buff(X) (time left) stacks(X) icd(X) for auras,
      dot(X) (time left) doton(X) dotlow(X) for bleeds, var('name') for the rotation's variables and raw('{json}') for the rest."""
    if not isinstance(text, str):
        return copy.deepcopy(text)
    return _value(ast.parse(re.sub(r'(?<![\w.])(\d*\.?\d+)(ms|s)\b', r"T('\1\2')", ' '.join(text.split())), mode='eval').body)


def _value(node):
    if isinstance(node, ast.BoolOp):
        return {'and' if isinstance(node.op, ast.And) else 'or': {'vals': [_value(v) for v in node.values]}}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return {'not': {'val': _value(node.operand)}}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return {'const': {'val': '-' + _value(node.operand)['const']['val']}}
    if isinstance(node, ast.Compare):
        sides = [node.left, *node.comparators]
        parts = [{'cmp': {'op': OPERATORS[type(op)], 'lhs': _value(a), 'rhs': _value(b)}} for op, a, b in zip(node.ops, sides, sides[1:])]
        return parts[0] if len(parts) == 1 else {'and': {'vals': parts}}
    if isinstance(node, ast.BinOp):
        return {'math': {'op': OPERATORS[type(node.op)], 'lhs': _value(node.left), 'rhs': _value(node.right)}}
    if isinstance(node, ast.Constant):
        return {'const': {'val': str(node.value).lower() if isinstance(node.value, bool) else str(node.value)}}
    if isinstance(node, ast.Name):
        return copy.deepcopy(VALUES[node.id])
    if isinstance(node, ast.Call):
        name = node.func.id
        if name == 'T':
            return {'const': {'val': node.args[0].value}}
        if name in ('min', 'max'):
            return {name: {'vals': [_value(a) for a in node.args]}}
        if name == 'var':
            return {'variableRef': {'name': node.args[0].value}}
        if name == 'raw':
            return json.loads(node.args[0].value)
        kind, field = CALLS[name]
        return {kind: {field: _spell(node.args[0])}}
    raise ValueError('not understood: ' + ast.dump(node))


def _spell(node):
    if isinstance(node, ast.Name):
        return spell(node.id)
    numbers = [ast.literal_eval(a) for a in node.args]
    return {'itemId': numbers[0]} if node.func.id == 'item' else spell(tuple(numbers) if len(numbers) > 1 else numbers[0])


def entry(action, condition=None):
    """A priority list entry for an action message."""
    return {'action': {**({'condition': E(condition)} if condition is not None else {}), **copy.deepcopy(action)}}


def cast(name, condition=None):
    """An entry that casts a spell: a name in SPELLS, an id, an (id, tag) pair, or {'itemId': ID}."""
    return entry({'castSpell': {'spellId': spell(name)}}, condition)


def rule(name, condition, *others):
    """variables for a rotation: rule('pool', 'rage < 40', ...) is its valueVariables."""
    pairs = [(name, condition), *others]
    return [{'name': n, 'value': E(c)} for n, c in pairs]


def root():
    return WORKSPACE.resolve().parent.parent


def settle(workspace):
    """Work in this workspace, on the CPUs its run was given and behind the run's own scoring."""
    global WORKSPACE
    WORKSPACE = Path(workspace)
    if hasattr(os, 'sched_setaffinity'):
        os.sched_setaffinity(0, load(root() / 'manifest.json')['cpu_affinity'])
    os.nice(5)


def load(path):
    return json.loads(Path(path).read_text())


def save(candidate, path):
    Path(path).write_text(json.dumps(candidate, indent=1))


def request(candidate):
    """The full simulator request of a candidate, checked against every rule the engine does not check."""
    checked, _ = arena.canonical(root(), candidate)
    return candidates.apply(load(root() / 'base-request.json'), checked)


def problems(builds):
    """{name: what is not legal about it} for the builds that are not legal."""
    found, sound = {}, {}
    for name, build in builds.items():
        try:
            sound[name] = request(build)
        except ValueError as error:
            found[name] = str(error)
    if sound:
        with tempfile.NamedTemporaryFile('w', suffix='.jsonl') as handle:
            handle.writelines(json.dumps(r) + '\n' for r in sound.values())
            handle.flush()
            out = subprocess.run([str(root() / 'engine/arena-sim'), 'check', '--requests', handle.name, '--policy',
                                  str(root() / 'gear-policy.json')], capture_output=True, text=True, check=True).stdout
        found.update({n: '; '.join(json.loads(line)['problems']) for n, line in zip(sound, out.splitlines())
                      if json.loads(line)['problems']})
    return found


def _bank():
    rules = load(root() / 'rules.json')
    return rules.get('bank') or {'targets': {'1': 1.0}, 'scales': {}, 'duration_min': rules['duration_seconds'] - rules['duration_variation'],
                                 'duration_max': rules['duration_seconds'] + rules['duration_variation']}


def measure(builds, targets=None, fights=1000, seed=None, base='candidate.json', threads=None):
    """{name: {targets: (gain, standard error, DPS)}} over the base build on the same fights, by number of enemies, with
    the gain in the round's score under 'score' (each number of enemies weighs as in the round's fights). fights is a
    number for each number of enemies. A build that fails has {'error': why}. In a round on replays of logged fights the
    default is those replays, under 'score' alone, and targets=[1, 2, 5] fights that many enemies from start to end."""
    bank = _bank()
    replays = bool(bank.get('replays')) and targets is None
    counts = ['score'] if replays else sorted(int(t) for t in bank['targets']) if targets is None else [targets] if isinstance(targets, int) else list(targets)
    seed = random.randrange(10**9, 2 * 10**9) if seed is None else seed
    spec, owners = {'scenarios': []}, []
    for i, n in enumerate(counts):
        part = banks.scenarios(bank if replays else {**bank, 'replays': None, 'targets': {str(n): 1.0}}, seed + i * 1000003, fights, ablate=False)
        spec = {**part, 'scenarios': spec['scenarios'] + part['scenarios']}
        owners += [n] * len(part['scenarios'])
    jobs, failed = {'': load(WORKSPACE / base) if isinstance(base, str) else base, **builds}, {}
    ready = {}
    for name, build in jobs.items():
        try:
            ready[name] = request(build)
        except ValueError as error:
            failed[name] = str(error)
    if '' in failed:
        raise ValueError('the base build: ' + failed[''])
    rows = banks.run_batch(root() / 'engine/arena-sim', list(ready.values()), spec, threads or THREADS,
                           policy=root() / 'gear-policy.json', values=True)
    scored = {}
    for name, row in zip(ready, rows):
        if row.get('error'):
            failed[name] = row['error']
            continue
        by = scored.setdefault(name, {})
        for owner, scenario in zip(owners, row['scenarios']):
            values, _ = by.setdefault(owner, ([], 1.0 if replays else scenario['scale']))
            values += [v * scenario['scale'] for v in scenario['dps_values']] if replays else scenario['dps_values']
    if '' in failed:
        raise ValueError('the base build: ' + failed[''])
    out, weights = {}, {n: float(bank['targets'].get(str(n), 0)) for n in counts}
    for name in builds:
        if name in failed:
            out[name] = {'error': failed[name]}
            continue
        result, total, variance, weight = {}, 0.0, 0.0, sum(weights.values())
        for n in counts:
            (mine, scale), (theirs, _) = scored[name][n], scored[''][n]
            gains = [a - b for a, b in zip(mine, theirs)]
            mean, error = statistics.fmean(gains), statistics.stdev(gains) / len(gains) ** 0.5
            result[n] = (mean, error, statistics.fmean(mine))
            if weight:
                total += weights[n] / weight * scale * mean
                variance += (weights[n] / weight * scale * error) ** 2
        if weight and len(counts) > 1:
            result['score'] = (total, variance ** 0.5, None)
        out[name] = result
    return out


def compare(builds, **options):
    """measure() as a table, the best first."""
    found = measure(builds, **options)
    order = sorted(found, key=lambda n: -(found[n].get('score') or next(iter(found[n].values()))
                                          if 'error' not in found[n] else (-1e9,))[0])
    lines = []
    for name in order:
        row = found[name]
        lines.append(f'{name:40} ' + (f'FAILED {row["error"][:300]}' if 'error' in row else '  '.join(
            f'{k}: {g:+.1f} +-{e:.1f}' + (f' ({d:.0f})' if d else '') for k, (g, e, d) in row.items())))
    return '\n'.join(lines)


def _regress(rows, values, groups):
    """Least squares with a constant: [(effect, standard error)] of each column of rows, or None for a column that the
    others determine. Rows of one group share their luck, so the error comes from the spread between the groups."""
    rows = [[1.0, *row] for row in rows]
    size = len(rows[0])
    table = [[sum(r[i] * r[j] for r in rows) for j in range(size)] + [float(i == j) for j in range(size)] for i in range(size)]
    lost = set()
    for i in range(size):
        if table[i][i] < 1e-6 * len(rows):
            lost.add(i)
            table[i] = [0.0] * (2 * size)
            continue
        table[i] = [x / table[i][i] for x in table[i]]
        for j in range(size):
            if j != i and table[j][i]:
                factor = table[j][i]
                table[j] = [a - factor * b for a, b in zip(table[j], table[i])]
    sums = [sum(r[i] * v for r, v in zip(rows, values)) for i in range(size)]
    effects = [sum(a * b for a, b in zip(table[i][size:], sums)) for i in range(size)]
    left = [v - sum(e * x for e, x in zip(effects, r)) for r, v in zip(rows, values)]
    names = sorted(set(groups))
    def error(i):
        shares = dict.fromkeys(names, 0.0)
        for r, u, g in zip(rows, left, groups):
            shares[g] += u * sum(a * x for a, x in zip(table[i][size:], r))
        return (sum(s * s for s in shares.values()) * len(names) / (len(names) - 1) * (len(rows) - 1) / max(1, len(rows) - size + len(lost))) ** 0.5
    return [None if i in lost else (effects[i], error(i)) for i in range(1, size)]


def experiment(build, changes, builds=200, fights=120, targets=None, seed=None, threads=None, sets=20):
    """What each of many changes to a build is worth, measured together. changes is {name: function}, each function
    editing the candidate it is given; functions in one {name: [function, ...]} exclude each other. Each of `builds`
    copies gets a random half of the changes, and a regression over their gains gives every change its own DPS and
    standard error, in the company of the others. The copies fight in `sets` groups, each on fights of its own beside
    the build, because what changes gain on the same fights shares those fights' luck. Leave out changes that cost
    tens of DPS, such as dropping Whirlwind: they swamp the small ones. Confirm the best ones together with
    compare(): the best of many changes looks better than it is. Returns a table, the best first."""
    rng, columns = random.Random(seed), []
    for name, change in changes.items():
        options = change if isinstance(change, (list, tuple)) else [change]
        columns += [(name, k, f'{name}[{k}]' if len(options) > 1 else name, option) for k, option in enumerate(options)]
    drawn, copies = [], {}
    for number in range(builds):
        chosen = {name: rng.choice([None, *range(len(change))]) if isinstance(change, (list, tuple)) else 0 if rng.random() < .5 else None
                  for name, change in changes.items()}
        copies[str(number)], row = copy.deepcopy(build), []
        for name, k, _, option in columns:
            row.append(float(chosen[name] == k))
            if row[-1]:
                option(copies[str(number)])
        drawn.append(row)
    found = {}
    for group in range(sets):
        found.update(measure({str(n): copies[str(n)] for n in range(group, builds, sets)}, targets=targets, fights=fights, base=build, threads=threads))
    sound = [n for n in range(builds) if 'error' not in found[str(n)]]
    if len(sound) < len(columns) + 10:
        raise ValueError(f'{builds - len(sound)} of {builds} copies failed, such as: '
                         + next((found[str(n)]['error'][:300] for n in range(builds) if n not in sound), 'too few copies for the changes'))
    keys = sorted(found[str(sound[0])], key=lambda k: k != 'score')
    effects = {k: _regress([drawn[n] for n in sound], [found[str(n)][k][0] for n in sound], [n % sets for n in sound]) for k in keys}
    order = sorted(range(len(columns)), key=lambda i: -(effects[keys[0]][i] or (-1e9,))[0])
    lines = [f'{len(sound)} copies of {len(columns)} changes' + (f', {builds - len(sound)} failed' if len(sound) < builds else '')]
    return '\n'.join(lines + [f'{columns[i][2]:40} ' + '  '.join(f'{k}: ' + ('{:+.1f} +-{:.1f}'.format(*effects[k][i]) if effects[k][i] else 'not told apart')
                                                                for k in keys) for i in order])


def _simulate(candidate, targets, fights, seed, log=False, seconds=None):
    built, bank = request(candidate), _bank()
    encounter = built['encounter']
    if isinstance(targets, str):
        replay = next((r for r in bank.get('replays') or [] if r['name'] == targets), None)
        if replay is None:
            raise ValueError(f'No replay of {targets}: {", ".join(sorted({r["name"] for r in bank.get("replays") or []}))}')
        seconds = replay['seconds']
        encounter['targets'] = encounter['targets'][:1] + [
            {**encounter['targets'][0], 'id': 100400, 'targetInputs': [{'inputType': 'Number', 'numberValue': v} for stay in place for v in stay]}
            for place in replay['adds']]
    else:
        encounter['targets'] = [copy.deepcopy(encounter['targets'][0]) for _ in range(targets)]
    encounter['duration'] = seconds or (bank['duration_min'] + bank['duration_max']) / 2
    encounter['durationVariation'] = 0 if seconds else (bank['duration_max'] - bank['duration_min']) / 2
    built['simOptions'] = {'iterations': fights, 'randomSeed': str(seed), 'useLabeledRands': True, **({'debugFirstIteration': True} if log else {})}
    with tempfile.TemporaryDirectory() as folder:
        source, output = Path(folder) / 'request.json', Path(folder) / 'result.json'
        source.write_text(json.dumps(built))
        process = subprocess.run([str(root() / 'engine/arena-sim'), 'sim', '--request', str(source), '--output', str(output), '--threads',
                                  str(THREADS), '--policy', str(root() / 'gear-policy.json')], capture_output=True, text=True)
        if process.returncode:
            raise ValueError(process.stderr[-2000:])
        return json.loads(output.read_text())


def _label(identity, names):
    """A spell, item or other action as its name, with its tag (such as 14 for a main-hand strike)."""
    spell_id, item_id = identity.get('spellId'), identity.get('itemId')
    name = (names['spells'].get(str(spell_id)) if spell_id else names['items'].get(str(item_id)) if item_id else None) or \
        identity.get('otherId') or str(spell_id or item_id or '?')
    return name + (f"/{identity['tag']}" if identity.get('tag') else '')


def breakdown(candidate, targets=1, fights=1000, seed=77):
    """Where the damage and the rage come from against a number of enemies, all with the raid's armor debuffs, or in the
    replay of a boss fight, by its name: casts a minute, damage a second, its share, damage a landed hit, crit and avoidance for each ability, rage gained and lost
    for each source, and the buffs' uptimes."""
    result = _simulate(candidate, targets, fights, seed)
    me, names = result['raidMetrics']['parties'][0]['players'][0], load(root() / 'id-names.json')
    seconds = result.get('avgIterationDuration') or (_bank()['duration_min'] + _bank()['duration_max']) / 2
    total = me['dps']['avg']
    kinds = ('casts', 'hits', 'crits', 'glances', 'misses', 'dodges', 'parries', 'damage', 'ticks', 'critTicks')
    lines, rows = [f'{total:.1f} DPS against {targets}, fights of {seconds:.0f} s on average'], []
    for action in me['actions']:
        hits = {k: sum(float(t.get(k) or 0) for t in action.get('targets', [])) for k in kinds}
        landed = hits['hits'] + hits['crits'] + hits['glances'] + hits['ticks'] + hits['critTicks']
        if hits['damage'] or hits['casts']:
            tries = landed + hits['misses'] + hits['dodges'] + hits['parries']
            rows.append((hits['damage'] / fights / seconds, _label(action['id'], names), hits['casts'] / fights / seconds * 60, landed and hits['damage'] / landed,
                         landed and (hits['crits'] + hits['critTicks']) / landed * 100, tries and (tries - landed) / tries * 100))
    lines += [f'  {name:32} {casts:6.1f} casts/min  {dps:7.1f} DPS {dps / total * 100:5.1f}%  {hit:6.0f} a hit  {crit:4.0f}% crit  {lost:4.1f}% avoided'
              for dps, name, casts, hit, crit, lost in sorted(rows, reverse=True) if dps or casts >= .1]
    for resource in me.get('resources', []):
        gain, actual = float(resource.get('gain') or 0), float(resource.get('actualGain') or 0)
        if 'Rage' in str(resource.get('type')) and abs(gain) / fights / seconds * 60 >= .5:
            lines.append(f"  rage {gain / fights / seconds * 60:+7.1f}/min  {(gain - actual) / fights / seconds * 60:5.1f} lost at the cap  {_label(resource['id'], names)}")
    for aura in sorted(me.get('auras', []), key=lambda a: -float(a.get('uptimeSecondsAvg') or 0)):
        if 0.01 < (up := float(aura.get('uptimeSecondsAvg') or 0) / seconds) < .995:
            lines.append(f'  up {up * 100:5.1f}%  {_label(aura["id"], names)}')
    return '\n'.join(lines)


def timeline(candidate, targets=1, seed=77, start=-15, end=40, seconds=180, keep=None):
    """The log of one fight between two times, against a number of enemies for a given length or in the replay of a boss
    fight, by its name; keep is a pattern lines must match."""
    lines = _simulate(candidate, targets, 1, seed, log=True, seconds=seconds).get('logs', '').splitlines()
    out = []
    for line in lines:
        at = re.match(r'\[(-?[\d.]+)\]', line)
        if at and start <= float(at[1]) <= end and (not keep or re.search(keep, line)):
            out.append(line)
    return '\n'.join(out)
