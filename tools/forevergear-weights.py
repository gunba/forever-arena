#!/usr/bin/env python3
"""Stat weights for ForeverGear from the official WoWSims engine, measured on arena builds.

Each profile is an arena run's confirmed winner (or a request standing in for it), scored on the run's own fight bank
(its target counts, lengths, starting rages and calibrated scales) as in the arena, with the same fights for every probe.
Item swap sets and swap actions are removed first, so every probe measures one set of gear worn in every fight.

- Flat weights: the score change per point of a stat added as WoWSims adds its stat-weight probes (Player.bonus_stats),
  over the change per point of Strength. Hit and expertise are probed upward only.
- cap_models: the character's total of a capped stat is set to each probe point; measured_segments are the values per
  point between neighbouring points and segments the same pooled to non-increasing values, floored at 0. base is the
  reference total less what the reference items carry themselves, and base_parts splits it by WoWSims' stat stages.
- weapon_model: each weapon is replaced by a copy (Player.database) with another speed, its DPS scaled by 0.6, 1 and
  1.4, at +0 and +600 attack power. Each speed's change against the weapon's own speed at the same DPS and attack power
  is fitted to h_weapon_dps * D + h_ap14 * AP / 14 + h_const, as wow-forever-sim's export did. The copies keep the
  weapon's stats and skill but not its procs.

A feral druid fights with its form's paw, which takes the weapon's DPS at a fixed speed and the feral combat skill
rather than the weapon's: its weapon DPS is the flat two_hand_weapon_dps weight, and it has no weapon_model and no
weapon skill. "+N Weapon Damage" adds N to each paw swing as one point of weapon DPS does, so weapon_damage takes that
weight; the physical damage stat the other profiles probe for it adds to every physical hit instead, bleeds and
finishers included.

A tank profile scores threat on its run's bank (<key>_threat); <key>_lambda_X adds X times the relative change in time
to die: health over damage taken per second in the bank's 300 s single-target guard fight.

A PvP profile scores its run's bank as the arena does (metric pvp: damage dealt before death), with the tank's stats and
the Frost and Shadow resistances the bank's casters meet, and cap models for hit, crit and expertise only. Its meta gives
the share of damage taken that is magic: the casters' spells, over all damage taken in the bank's fights.

The output is ForeverGear's weight export (schema 2): per point as items show it, *_pct per 1%, Strength = 1. It has
no item or enchant effect values and no weapon models without Windfury Totem.

usage: tools/forevergear-weights.py --out FILE [--fights N] [--threads N] [--request KEY=FILE] KEY=RUN[:tank|:pvp] ...
  RUN is a run directory or its name under ~/.cache/forever-arena/runs; :tank marks a tank profile, :pvp a PvP one; --request measures
  KEY on another request (such as the winner with an item replaced) instead of the run's winner-request.json."""
import argparse, copy, datetime, hashlib, json, subprocess, sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import bank as banks

RUNS = Path.home() / '.cache/forever-arena/runs'
ENGINE = ROOT / 'build/arena-sim'
DB = ROOT / 'upstream/assets/database/db.json'
SEED = 9301000001
LEVEL_SKILL = 300            # level 60 x 5
CRIT_PER_AGI = {'ClassWarrior': 0.05, 'ClassDruid': 0.05}   # level 60, upstream's CritPerAgiMaxLevel
TREES = {'ClassWarrior': ['arms', 'fury', 'protection'], 'ClassDruid': ['balance', 'feral', 'restoration']}

# proto Stat and PseudoStat indices
STR, AGI, AP, HIT_RATING, CRIT_RATING, EXPERTISE_RATING, DEFENSE, BLOCK_RATING, HEALTH = 0, 1, 14, 17, 18, 21, 22, 23, 29
PS_HIT, PS_CRIT, PS_BLOCK, PS_EXPERTISE = 12, 14, 16, 27
MH, OH = 14, 15
SHIELD, TWO_HAND = 7, 4      # WeaponTypeShield, HandTypeTwoHand
MELEE_SKILLS = ['WeaponSkillAxes', 'WeaponSkillTwoHandedAxes', 'WeaponSkillMaces', 'WeaponSkillTwoHandedMaces',
                'WeaponSkillSwords', 'WeaponSkillTwoHandedSwords', 'WeaponSkillPolearms', 'WeaponSkillStaves',
                'WeaponSkillDaggers', 'WeaponSkillFistWeapons']
ONE_HAND_SKILL = {1: 'WeaponSkillAxes', 2: 'WeaponSkillDaggers', 3: 'WeaponSkillFistWeapons', 4: 'WeaponSkillMaces',
                  9: 'WeaponSkillSwords'}
TWO_HAND_SKILL = {1: 'WeaponSkillTwoHandedAxes', 4: 'WeaponSkillTwoHandedMaces', 6: 'WeaponSkillPolearms',
                  8: 'WeaponSkillStaves', 9: 'WeaponSkillTwoHandedSwords'}

# name: (proto Stat index or None, PseudoStat index or None, step, upward only, probe points per item point). Percents
# go in as the percent PseudoStats items state; haste as HasteRating, 10 per percent.
PROBES = {
    'str': (0, None, 10, False, 1), 'agi': (1, None, 10, False, 1), 'sta': (2, None, 10, False, 1),
    'ap': (14, None, 20, False, 1),
    'hit_pct': (None, PS_HIT, 1, True, 1), 'crit_pct': (None, PS_CRIT, 1, False, 1), 'haste_pct': (19, None, 10, False, 10),
    'expertise_pct': (None, PS_EXPERTISE, 1, True, 1), 'weapon_damage': (37, None, 4, False, 1),
    'mh_weapon_dps': (None, 0, 5, False, 1), 'oh_weapon_dps': (None, 1, 5, False, 1),
    'armor': (27, None, 100, False, 1), 'defense': (DEFENSE, None, 5, False, 1), 'dodge_pct': (None, 4, 1, False, 1),
    'parry_pct': (None, 5, 1, False, 1), 'block_pct': (None, PS_BLOCK, 1, False, 1), 'block_value': (24, None, 10, False, 1),
    'feral_ap': (16, None, 20, False, 1), 'int': (3, None, 10, False, 1), 'spi': (13, None, 10, False, 1),
    'mp5': (31, None, 5, False, 1), 'frost_resist': (34, None, 10, False, 1), 'shadow_resist': (36, None, 10, False, 1),
}
DPS_STATS = ['str', 'agi', 'ap', 'hit_pct', 'crit_pct', 'haste_pct', 'expertise_pct', 'weapon_damage', 'mh_weapon_dps']
TANK_STATS = DPS_STATS + ['sta', 'armor', 'defense', 'dodge_pct', 'parry_pct', 'block_pct', 'block_value']
PVP_STATS = TANK_STATS + ['frost_resist', 'shadow_resist']
# Powershifting spends mana, so the cat's mana stats count.
FERAL_STATS = [s for s in DPS_STATS if s != 'weapon_damage'] + ['feral_ap', 'int', 'spi', 'mp5']

# Capped stats: (probe totals, Stat index, PseudoStat index, item rating Stat index, rating per point). Hit goes in 1%
# steps to 12% (past the 8% cap on specials and single-wield swings), for dual wielders then 2% steps to 30% (past the
# 27% white cap), and starts at the build's hit without its items' hit.
CAPS = {
    'hit_pct': (None, None, PS_HIT, HIT_RATING, 10),
    'crit_pct': ([10, 15, 20, 25, 30, 35, 40, 45, 50, 60], None, PS_CRIT, CRIT_RATING, 14),
    'expertise_pct': ([0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20], None, PS_EXPERTISE, EXPERTISE_RATING, 10),
    'defense': ([0, 40, 80, 110, 140, 170, 220], DEFENSE, None, DEFENSE, 1),
    'block_pct': ([5, 10, 15, 20, 25, 30, 40, 50], None, PS_BLOCK, BLOCK_RATING, 5),
}
HIT_SINGLE, HIT_DUAL = list(range(1, 13)), list(range(1, 13)) + list(range(14, 31, 2))
SKILL_POINTS = [0, 5, 10, 15, 20]   # weapon skill above level x 5
DPS_CAPS, TANK_CAPS = ['hit_pct', 'crit_pct', 'expertise_pct'], ['hit_pct', 'crit_pct', 'expertise_pct', 'defense', 'block_pct']
SPEEDS = {'mh': [1.5, 1.8, 2.1, 2.4, 2.7, 3.0], 'oh': [1.3, 1.5, 1.7, 2.0, 2.3, 2.6, 2.9], '2h': [2.6, 2.9, 3.2, 3.5, 3.8, 4.1]}
SLOT = {'mh': MH, 'oh': OH, '2h': MH}
MULTS, GRID_AP = [0.6, 1.0, 1.4], [0, 600]
LAMBDAS = (0.5, 1)
SIM_ITEM_FIELDS = ('id', 'name', 'type', 'armorType', 'weaponType', 'handType', 'rangedWeaponType', 'qualityModifier',
                   'weaponSpeed', 'scalingOptions', 'pseudoStats', 'classAllowlist', 'spellSchool')
ITEMS = {}


def items():
    if not ITEMS:
        ITEMS.update({e['id']: e for e in json.loads(DB.read_text())['items']})
    return ITEMS


def run_dir(name):
    path = Path(name)
    return path if path.is_dir() else RUNS / name


def player_of(request):
    return request['raid']['parties'][0]['players'][0]


def worn(request, slot):
    entries = player_of(request).get('equipment', {}).get('items', [])
    return entries[slot] if len(entries) > slot and entries[slot].get('id') else None


def bonus(request, stat, pseudo, amount):
    request = copy.deepcopy(request)
    # WoWSims reads the percent PseudoStats only alongside a stats array, so both are always given.
    extra = player_of(request).setdefault('bonusStats', {})
    values, pseudo_values = extra.setdefault('stats', [0.0] * 39), extra.setdefault('pseudoStats', [0.0] * 37)
    if stat is not None:
        values[stat] += amount
    if pseudo is not None:
        pseudo_values[pseudo] += amount
    return request


def probe(request, name, amount):
    return bonus(request, PROBES[name][0], PROBES[name][1], amount)


def with_skill(request, shift):
    """Every melee weapon skill moved by shift points: the stated skill replaces the level-based one, and race and items
    still add on top of it."""
    request = copy.deepcopy(request)
    player_of(request)['weaponSkills'] = [{'skill': s, 'value': LEVEL_SKILL + shift} for s in MELEE_SKILLS]
    return request


def with_weapon(request, slot, speed, mult):
    """The weapon in slot replaced by a copy with this speed and its DPS times mult, at the same damage spread."""
    request = copy.deepcopy(request)
    player = player_of(request)
    entry = player['equipment']['items'][slot]
    item = items()[entry['id']]
    scaling = copy.deepcopy(item['scalingOptions']['0'])
    low, high = scaling['weaponDamageMin'], scaling['weaponDamageMax']
    dps = (low + high) / 2 / item['weaponSpeed'] * mult
    spread = (high - low) / (high + low)
    scaling.update(weaponDamageMin=dps * speed * (1 - spread), weaponDamageMax=dps * speed * (1 + spread), unroundedDps=dps)
    copy_id = 1_500_000_000 + int(hashlib.sha1(f'{item["id"]}:{slot}:{speed}:{mult}'.encode()).hexdigest()[:8], 16) % 500_000_000
    sim_item = {k: item[k] for k in SIM_ITEM_FIELDS if k in item}
    sim_item.update(id=copy_id, name=item['name'] + ' (probe)', weaponSpeed=speed, scalingOptions={'0': scaling})
    player.setdefault('database', {}).setdefault('items', []).append(sim_item)
    entry['id'] = copy_id
    return request


def score(request, spec, threads):
    out = banks.run(ENGINE, request, spec, threads)
    return sum(s['mean_dps'] * s['scale'] * s['fights'] for s in out['scenarios']) / sum(s['fights'] for s in out['scenarios'])


def sheet(request):
    out = subprocess.run([ENGINE, 'stats', '--request', '/dev/stdin'], input=json.dumps(request), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)


def stage_value(stats, stat, pseudo):
    values = stats.get('stats', []) if stat is not None else stats.get('pseudoStats', [])
    index = stat if stat is not None else pseudo
    return values[index] if len(values) > index else 0.0


def item_amount(request, rating, pseudo, per_point):
    """What the worn items carry of a stat themselves, in item points (enchants and set bonuses not included)."""
    total = 0.0
    for entry in player_of(request).get('equipment', {}).get('items', []):
        item = items().get(entry.get('id'))
        if not item:
            continue
        stats = (item.get('scalingOptions') or {}).get('0', {}).get('stats') or {}
        total += stats.get(str(rating), 0) / per_point
        extra = item.get('pseudoStats') or []
        if pseudo is not None and len(extra) > pseudo:
            total += extra[pseudo]
    return total


def item_skill(request, skill):
    total = 0
    for entry in player_of(request).get('equipment', {}).get('items', []):
        item = items().get(entry.get('id'))
        for value in ((item or {}).get('scalingOptions') or {}).get('0', {}).get('weaponSkills', []):
            if value.get('skill') == skill:
                total += value.get('value', 0)
    return total


def base_parts(ref, stat, pseudo, own, crit_per_agi):
    """The non-item part of a stat's total by WoWSims' stat stages (base, gear, talents, buffs, consumables, final),
    each net of the crit its Agility brings (crit_per_agi percent per point; 0 for stats other than crit)."""
    k = crit_per_agi
    agility = bool(k)
    v = {s: stage_value(ref[s], stat, pseudo) for s in ('baseStats', 'gearStats', 'talentsStats', 'consumesStats', 'finalStats')}
    a = {s: stage_value(ref[s], AGI, None) for s in v}
    step = lambda lo, hi: (v[hi] - v[lo]) - (a[hi] - a[lo]) * k
    parts = {'talents': round(step('gearStats', 'talentsStats'), 2), 'buffs': round(step('talentsStats', 'consumesStats'), 2),
             'set_bonuses_and_enchants': round(step('baseStats', 'gearStats') - own, 2)}
    if agility:
        parts['agility_crit_at_reference'] = round(a['finalStats'] * k, 2)
    parts['class_and_race'] = round(v['finalStats'] - own - sum(parts.values()), 2)
    return parts


def concave(points, slopes):
    """Closest non-increasing slopes (pool adjacent violators, weighted by interval width), floored at 0."""
    blocks = []
    for i, s in enumerate(slopes):
        blocks.append([s, points[i + 1] - points[i], 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            (a, wa, na), (c, wc, nc) = blocks[-2], blocks[-1]
            blocks[-2:] = [[(a * wa + c * wc) / (wa + wc), wa + wc, na + nc]]
    return [max(0.0, v) for v, _, n in blocks for _ in range(n)]


def curve(points, values):
    raw = [(values[i + 1] - values[i]) / (points[i + 1] - points[i]) for i in range(len(points) - 1)]
    fit = concave(points, raw)
    segs = lambda sl: [[round(points[i + 1], 2), round(x, 3)] for i, x in enumerate(sl[:-1])] + [[None, round(sl[-1], 3)]]
    return {'segments': segs(fit), 'measured_segments': segs(raw), 'concave_as_measured': fit == [max(0.0, x) for x in raw],
            'probe_points': [round(p, 2) for p in points]}


def spec_of(cls, talents):
    points = [sum(int(c) for c in tree) for tree in (talents.split('-') + ['', '', ''])[:3]]
    return TREES[cls][points.index(max(points))]


def one_set(request):
    """The request with its item swap set and swap actions removed.

    ForeverGear values each item as worn in every fight. A swap set (such as a pack set put on before the pull) would
    replace the probed items in some fights: the weapon model's probe weapon would count only where the main set is
    worn, while the flat weapon-DPS probe adds to whatever weapon is in the hand."""
    request = copy.deepcopy(request)
    player = player_of(request)
    player.pop('itemSwap', None)
    rotation = player.get('rotation') or {}
    for key in ('prepullActions', 'priorityList'):
        if key in rotation:
            rotation[key] = [a for a in rotation[key] if 'itemSwap' not in (a.get('action') or {})]
    return request


def magic_share(request, bank, threads):
    """The share of damage taken in the bank's fights that comes from its opponents' spells: those of the arena's PvP
    stand-in (engine/pvp.go) with a spell school and no melee swing."""
    casters = {o['name'] for o in bank.get('opponents', []) if o['target'].get('id') == 100100
               and not o['target'].get('swingSpeed') and (o['target'].get('targetInputs') or [{}])[0].get('numberValue', 0) > 0}
    rows = banks.run(ENGINE, request, banks.scenarios({**bank, 'metric': 'dtps'}, SEED, 20000, ablate=False), threads)['scenarios']
    taken = lambda names: sum(r['mean_dps'] * r['fights'] for r in rows if r.get('opponent') in names)
    return round(taken(casters) / taken({r.get('opponent') for r in rows}), 3)


def measure(key, run, kind, fights, threads, request_path=None):
    tank, pvp = kind == 'tank', kind == 'pvp'
    rules = json.loads((run / 'rules.json').read_text())
    request = one_set(json.loads((request_path or run / 'winner-request.json').read_text()))
    bank = rules['bank']
    if request_path:
        # Another request, such as a gear search's, may carry its profile's encounter rather than the run's.
        request = banks.bank_encounter(request, bank)
    spec = banks.scenarios(bank, SEED, fights, ablate=False)
    survival = None
    if tank:
        guard = next(g for g in banks.guards(bank) if g['metric'] == 'dtps')
        survival = banks.parse_scenarios(guard, SEED + 50_000_000, max(fights // 4, 2000))
    cls = player_of(request)['class']
    feral = cls == 'ClassDruid'
    if feral and tank:
        raise SystemExit(f'{key}: bear tanks are not measured')
    crit_per_agi = CRIT_PER_AGI[cls]
    mh, oh = worn(request, MH), worn(request, OH)
    mh_item, oh_item = items()[mh['id']], items().get((oh or {}).get('id'))
    weapons = ('feral' if feral else '2h' if mh_item.get('handType') == TWO_HAND else
               'shield' if oh_item and oh_item.get('weaponType') == SHIELD else 'dw' if oh_item else '1h')
    slots = {'2h': ['2h'], 'shield': ['mh'], 'dw': ['mh', 'oh'], '1h': ['mh'], 'feral': []}[weapons]
    stats = (FERAL_STATS if feral else PVP_STATS if pvp else TANK_STATS if tank else DPS_STATS) + (
        ['oh_weapon_dps'] if weapons == 'dw' else [])
    # Under damage before death, defense and block gain more the less damage gets through (time to die is health over
    # damage taken), which the non-increasing cap curves cannot show, so a PvP profile curves only hit, crit and expertise.
    caps = TANK_CAPS if tank else DPS_CAPS

    def values(req):
        threat = score(req, spec, threads)
        if survival is None:
            return threat, None
        return threat, sheet(req)['finalStats']['stats'][HEALTH] / max(score(req, survival, threads), 1e-9)

    def log(*parts):
        print(key, *parts, file=sys.stderr, flush=True)

    ref = sheet(request)
    base = values(request)
    flat = {}
    for name in stats:
        step, upward = PROBES[name][2], PROBES[name][3]
        up = values(probe(request, name, step))
        down = base if upward else values(probe(request, name, -step))
        flat[name] = (up, down, step if upward else 2 * step)
        log(name, up, down)

    capped = {}
    for name in caps:
        points, stat, pseudo, rating, per_point = CAPS[name]
        total = stage_value(ref['finalStats'], stat, pseudo)
        own = item_amount(request, rating, pseudo, per_point)
        if name == 'hit_pct':
            start = max(total - own, 0)
            points = [start] + [t for t in (HIT_DUAL if weapons == 'dw' else HIT_SINGLE) if t > start]
        results = [values(bonus(request, stat, pseudo, p - total)) for p in points]
        capped[name] = (points, results, total, own,
                        base_parts(ref, stat, pseudo, own, crit_per_agi if name == 'crit_pct' else 0.0))
        log(name, [round(r[0], 1) for r in results])

    skill_results = None
    if not feral:
        mh_skill = (TWO_HAND_SKILL if weapons == '2h' else ONE_HAND_SKILL).get(mh_item.get('weaponType'))
        skill_values = {s['skill']: s['value'] for s in ref.get('weaponSkills', [])}
        skill_total = skill_values.get(mh_skill, LEVEL_SKILL) - LEVEL_SKILL
        skill_own = item_skill(request, mh_skill)
        skill_points = sorted(set(SKILL_POINTS + [skill_total, skill_total + 5, skill_total + 10]))
        skill_results = [values(with_skill(request, p - skill_total)) for p in skill_points]
        log('weapon_skill', [round(r[0], 1) for r in skill_results])

    grids = {}
    for slot in slots:
        item = items()[worn(request, SLOT[slot])['id']]
        s0 = item['weaponSpeed']
        scaling = item['scalingOptions']['0']
        d0 = (scaling['weaponDamageMin'] + scaling['weaponDamageMax']) / 2 / s0
        speeds = sorted(set(SPEEDS[slot] + [s0]))
        grid = {(s, m, ap): values(with_weapon(bonus(request, AP, None, ap), SLOT[slot], s, m))
                for s in speeds for m in MULTS for ap in GRID_AP}
        aps = [sheet(with_weapon(bonus(request, AP, None, ap), SLOT[slot], s0, 1.0))['finalStats']['stats'][AP] for ap in GRID_AP]
        grids[slot] = (s0, d0, speeds, grid, aps)
        log(slot, 'grid done')

    variants = [(f'{key}_threat', 0)] + [(f'{key}_lambda_{str(l).replace(".", "_")}', l) for l in LAMBDAS] if tank else [(key, 0)]
    profiles, models = {}, {}
    spec_name = spec_of(cls, player_of(request)['talentsString'])
    for name, lam in variants:
        def value(res):
            v = res[0] / base[0] - 1
            return v + lam * (res[1] / base[1] - 1) if lam else v
        unit = (value(flat['str'][0]) - value(flat['str'][1])) / flat['str'][2]
        worth = lambda res: value(res) / unit
        weights = {s: round((worth(up) - worth(down)) / span * PROBES[s][4], 3) for s, (up, down, span) in flat.items()}
        if weapons in ('2h', 'feral'):
            weights['two_hand_weapon_dps'] = weights.pop('mh_weapon_dps')
        if feral:
            weights['weapon_damage'] = weights['two_hand_weapon_dps']
        if skill_results:
            sv = [worth(r) for r in skill_results]
            at = {p: v for p, v in zip(skill_points, sv)}
            weights['weapon_skill'] = round((at[skill_total + 5] - at[skill_total]) / 5, 3)
            weights['weapon_skill_after5'] = round((at[skill_total + 10] - at[skill_total + 5]) / 5, 3)
        cap_models = {}
        for stat, (points, results, total, own, parts) in capped.items():
            model = curve(points, [worth(r) for r in results])
            model.update(base=round(total - own, 2), reference_total=round(total, 2), base_parts=parts)
            if stat == 'crit_pct':
                model.update(agility_per_crit_pct=round(1 / crit_per_agi, 2),
                             agility_at_reference=round(stage_value(ref['finalStats'], AGI, None)),
                             reference_crit_cap=round(ref.get('meleeCritCap', {}).get('critCap', 0), 2),
                             level_rule='level 60 only')
            cap_models[stat] = model
        if skill_results:
            skill_model = curve(skill_points, sv)
            skill_model.update(base=round(skill_total - skill_own, 2), reference_total=round(skill_total, 2))
            cap_models['weapon_skill'] = skill_model
        weights['cap_models'] = cap_models

        model = {}
        for slot, (s0, d0, speeds, grid, aps) in grids.items():
            slopes = [(worth(grid[(s0, 1.4, ap)]) - worth(grid[(s0, 0.6, ap)])) / (0.8 * d0) for ap in GRID_AP]
            a = float(np.mean(slopes))
            rows, worst = {}, 0.0
            for s in speeds:
                x, y = [], []
                for m in MULTS:
                    for ap, total_ap in zip(GRID_AP, aps):
                        x.append([m * d0, total_ap / 14, 1.0])
                        y.append(worth(grid[(s, m, ap)]) - worth(grid[(s0, m, ap)]))
                x, y = np.array(x), np.array(y)
                c, *_ = np.linalg.lstsq(x, y, rcond=None)
                worst = max(worst, float(np.abs(y - x @ c).max()))
                dv = c[0] * d0 + c[1] * aps[0] / 14 + c[2]
                rows[f'{s:g}'] = {'h_weapon_dps': round(float(c[0]), 4), 'h_ap14': round(float(c[1]), 4),
                                  'h_const': round(float(c[2]), 2), 'at_reference_str': round(float(dv), 1),
                                  'multiplier_at_reference': round(float(1 + dv / (a * d0)), 3) if abs(a * d0) > 1e-6 else 1.0}
            model[slot] = {'reference_speed': s0, 'reference_weapon_dps': round(d0, 2), 'reference_ap': round(aps[0]),
                           'ap_kind': 'melee', 'dps_weight_at_reference': round(a, 4),
                           'dps_weight_by_ap': [round(x, 4) for x in slopes], 'speed_terms': rows,
                           'fit_max_residual': round(worst, 2)}
        if model:
            models[name] = model

        player = player_of(request)
        label = (f'{spec_name.title()} PvP (damage before death)' if pvp else spec_name.title() if not tank else
                 'Protection Warrior, ' + {0: 'threat only', 0.5: 'threat + half survival', 1: 'threat + survival'}[lam])
        weights['meta'] = {
            'class': cls.removeprefix('Class').upper(), 'spec': spec_name,
            'role': 'pvp' if pvp else 'tank' if tank else 'dps',
            'label': label, 'weapons': weapons, 'weapon_model_key': name if model else None, 'main_stat': 'str',
            'race': player['race'].removeprefix('Race'),
            'run': run.name, 'request': str(request_path) if request_path else 'winner-request.json',
            'talents': player['talentsString'],
            'reference': {'ap': round(stage_value(ref['finalStats'], AP, None)),
                          'health': round(stage_value(ref['finalStats'], HEALTH, None)),
                          'melee_hit_pct': round(stage_value(ref['finalStats'], None, PS_HIT), 2),
                          'melee_crit_pct': round(stage_value(ref['finalStats'], None, PS_CRIT), 2)},
            **({'lambda': lam} if lam else {}),
            **({'score': 'damage dealt before death (DPS x character-sheet health / damage taken per second, per fight)',
                'magic_damage_share': magic_share(request, bank, threads)} if pvp else {})}
        profiles[name] = weights
    return profiles, models


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--fights', type=int, default=20000)
    parser.add_argument('--threads', type=int, default=20)
    parser.add_argument('--request', action='append', default=[], help='KEY=FILE')
    parser.add_argument('profiles', nargs='+', help='KEY=RUN[:tank|:pvp]')
    args = parser.parse_args()
    overrides = {k: Path(v).resolve() for k, v in (r.split('=', 1) for r in args.request)}
    profiles, models, sources = {}, {}, []
    for item in args.profiles:
        key, rest = item.split('=', 1)
        name, _, kind = rest.partition(':')
        run = run_dir(name)
        p, m = measure(key, run, kind, args.fights, args.threads, overrides.get(key))
        profiles.update(p)
        models.update(m)
        sources.append(f'{key}: {run.name}' + (f' ({overrides[key].name})' if key in overrides else ''))
    classes = {p['meta']['class'] for p in profiles.values()}
    if len(classes) != 1:
        raise SystemExit(f'one class per export, not {sorted(classes)}')
    commit = subprocess.run(['git', '-C', ROOT / 'upstream', 'rev-parse', '--short=10', 'HEAD'], capture_output=True,
                            text=True).stdout.strip()
    export = {
        'schema': 2, 'class': classes.pop(),
        'source': f'WoWSims Forever {commit} (official engine; forever-arena tools/forevergear-weights.py), '
                  f'{datetime.date.today().isoformat()}: arena winners on their own fight banks, {args.fights} fights '
                  'per probe, the same fights for every probe. ' + '; '.join(sources),
        'units': 'Weights are per point as items show it, normalised so Strength = 1. *_pct = per 1%; armor per armor '
                 'point; defense per Defense point; block_value per point; weapon_damage per "+N Weapon Damage"; '
                 '*_weapon_dps per point of weapon DPS (feral: the paw takes the weapon\'s DPS whatever its speed); '
                 'ap = "+N Attack Power"; feral_ap = "+N Attack Power in Cat, Bear and Dire Bear forms"; haste_pct per 1% attack speed; '
                 'weapon_skill per point on all wielded melee weapons for the first 5 points, weapon_skill_after5 '
                 'for the next 5.',
        'tank_merge': '<tank>_lambda_X = % threat on the arena tank bank + X * % longer time to die (health / damage '
                      'taken per second in its 300 s single-target fight); <tank>_threat is threat alone.',
        'cap_note': 'profiles.<p>.cap_models.<stat>: value per point of the character\'s total (base + gear), in the '
                    'units items show. segments = [[up_to_total, value_per_point], ..., [null, value_per_point]], made '
                    'non-increasing by pooling neighbouring intervals and floored at 0; measured_segments are the raw '
                    'values between probe_points. base = the reference total less the reference items\' own amount of '
                    'the stat (enchants and set bonuses stay in base); base_parts splits it into talents, buffs (raid '
                    'buffs and consumables), set_bonuses_and_enchants, class_and_race (race, class, stance) and, for '
                    'crit, agility_crit_at_reference, each net of the Agility it brings. Crit: the white-hit crit cap '
                    '(reference_crit_cap) rises one-for-one with hit and expertise, so the curve holds at the '
                    'reference hit. weapon_skill: points above level x 5 on every melee weapon skill.',
        'profiles': profiles,
        'weapon_model': {
            'formula': 'weapon_value = a * D + h_weapon_dps(s) * D + h_ap14(s) * AP / 14 + h_const(s) * AP / reference_ap. '
                       'D = weapon DPS, s = speed, AP = current melee attack power, a = dps_weight_at_reference. '
                       'Interpolate between listed speeds, clamp outside.',
            'notes': ["Look up a profile's model with meta.weapon_model_key.",
                      'Measured on probe copies of the reference weapon: its stats and skill, not its procs.'],
            'profiles': models},
    }
    args.out.write_text(json.dumps(export, indent=1) + '\n')
    print(f'wrote {args.out}: {", ".join(profiles)}')


if __name__ == '__main__':
    main()
