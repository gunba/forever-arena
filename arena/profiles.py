#!/usr/bin/env python3
"""The arena's maintained build profiles.

A profile is a full simulator request for one DPS or tank build plus what keeps a search on that build (its identity)
and where it came from. Profiles start as imports of the upstream UI's preset builds, made legal under the
gear policy and the raid's buff budget, and then change only when an arena winner is promoted into them.

    profiles.py import [--only KEY]   import or re-import upstream presets (see tools/presets/export.sh)
    profiles.py list                  list profiles
    profiles.py promote RUN [--candidate ID --note TEXT]
                                      write a finished run's confirmed winner (or a chosen legal candidate) into its profile
    profiles.py check [--fights N]    check every profile is legal and simulates; report DPS and the change since the last check
    profiles.py drift DIR [--accept]  compare freshly exported upstream presets with the ones the profiles came from

profiles/upstream-presets holds the exported presets the profiles came from, so a later upstream update can be
compared section by section. `drift --accept` makes DIR the new reference once the differences have been reviewed.
"""
import argparse
import copy
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import raid  # noqa: E402
import candidate as candidates  # noqa: E402

PROFILES = ROOT / 'profiles'
POLICY = PROFILES / 'gear-policy.json'
# Gear restrictions (tools/gear-restrictions.py): items a profile's builds may not use on top of the gear policy.
RESTRICTIONS = PROFILES / 'restrictions'
POLICIES = ROOT / 'build/policies'
ENGINE = ROOT / 'build/arena-sim'
EXPORTS = ROOT / 'build/upstream-presets'
SNAPSHOT = PROFILES / 'upstream-presets'
LAST_CHECK = ROOT / 'build/profile-check.json'

HUNTER_MELEE = [2973, 14260, 14261, 14262, 14263, 14264, 14265, 14266, 1495, 14269, 14270, 14271, 2974, 14267, 14268,
                1317257, 19306, 1242634, 20909, 20910]
RANGED_ONLY = {'name': 'melee attacks (Raptor Strike, Mongoose Bite, Wing Clip, Strider Kick, Counterattack or white swings); '
               'this is a ranged build, and the weave builds are separate profiles', 'spell_ids': HUNTER_MELEE, 'white_melee': True}
# Upstream preset file stem -> (profile key, extra identity)
KEYS = {
    'balance__default': ('balance', {}),
    'feral__bearweave_45s_fights': ('feral_bearweave', {'floors': [(1, 21)]}),
    'feral__default': ('feral', {'floors': [(1, 21)]}),
    'hunter__mm': ('hunter_mm', {'forbidden_actions': [RANGED_ONLY]}),
    'hunter__bm': ('hunter_bm', {'forbidden_actions': [RANGED_ONLY]}),
    'hunter__sv': ('hunter_sv', {'forbidden_actions': [RANGED_ONLY]}),
    'hunter__mm_weave': ('hunter_mm_weave', {}),
    'hunter__bm_weave': ('hunter_bm_weave', {}),
    'hunter__sv_weave': ('hunter_sv_weave', {}),
    'hunter__sv_melee': ('hunter_sv_melee', {}),
    'mage__arcane_arcane_fire': ('mage_arcane_fire', {}),
    'mage__arcane_arcane_frost': ('mage_arcane_frost', {}),
    'mage__arcane_arcane': ('mage_arcane', {}),
    'mage__ffb_ffb': ('mage_frostfire', {}),
    'mage__fire_fire': ('mage_fire', {}),
    'mage__frost_frost': ('mage_frost', {}),
    'retribution__unsealed_wrath': ('retribution_unsealed_wrath', {}),
    'retribution__holy_shock': ('retribution_holy_shock', {}),
    'priest__shadow_testing': ('shadow', {}),
    'priest__smite_testing': ('smite', {}),
    'rogue__asn_muti': ('rogue_assassination_mutilate', {}),
    'rogue__combat_muti': ('rogue_combat_mutilate', {}),
    'rogue__combat_ss': ('rogue_combat_sinister_strike', {}),
    'rogue__combat_bs': ('rogue_combat_backstab', {}),
    'rogue__combat_venom': ('rogue_combat_venom', {}),
    'rogue__subtlety_hemo': ('rogue_subtlety_hemorrhage', {}),
    'rogue__subtlety_bs': ('rogue_subtlety_backstab', {}),
    'elemental__testing': ('elemental', {}),
    'enhancement__testing': ('enhancement', {}),
    'warlock__demo_fire_brand': ('warlock_demonology_fire', {}),
    'warlock__demo_shadow_brand': ('warlock_demonology_shadow', {}),
    'warlock__destro': ('warlock_destruction', {}),
    'warlock__sm_ruin': ('warlock_sm_ruin', {}),
    'warlock__aff_wrack': ('warlock_affliction', {}),
    'warrior__fury_pre_bis': ('warrior_fury', {'weapon_style': 'dual wield', 'floors': [(1, 21)]}),
    'warrior__arms_pre_bis': ('warrior_arms', {'weapon_style': 'two-hand', 'free_talents': True}),
    'warrior_protection__default': ('warrior_tank', {}),
    'paladin_protection__default': ('paladin_tank', {}),
}
# A tree with at least this many points in the starting build is part of the build's identity.
IDENTITY_TREE_POINTS = 11
TREE_SLACK = 3
# A fixed length: with a varied one WoWSims draws each fight's length up front and the APL's remaining time
# and execute phase read it exactly, so a rotation could time its cooldowns to an end no player can know.
ENCOUNTER_SECONDS = 300
ENCOUNTER_VARIATION = 0


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def tree_points(talents):
    return [sum(int(c) for c in part if c.isdigit()) for part in (talents.split('-') + ['', '', ''])[:3]]


def identity(talents, extra=None, slack=TREE_SLACK):
    """Talent bounds anchored at the given talents: identity trees keep their points less the slack, and the
    other trees may gain at most the slack, so a search cannot drift into another build."""
    points = tree_points(talents)
    if (extra or {}).get('free_talents'):
        # Any talents: the build is held only by its weapon style and forbidden actions.
        return {'anchor_talents': talents, 'tree_slack': slack, 'tree_floors': [], 'tree_caps': [],
                'forbidden_actions': extra.get('forbidden_actions', []),
                **({'weapon_style': extra['weapon_style']} if extra.get('weapon_style') else {})}
    if (extra or {}).get('floors'):
        # A fixed rule, such as more than 20 points in the spec's tree, instead of slack around the anchor.
        return {'anchor_talents': talents, 'tree_slack': slack,
                'tree_floors': [{'tree': tree, 'points': minimum, 'anchor': points[tree], 'fixed': True}
                                for tree, minimum in extra['floors']],
                'tree_caps': [], 'forbidden_actions': extra.get('forbidden_actions', []),
                **({'weapon_style': extra['weapon_style']} if extra.get('weapon_style') else {})}
    trees = [i for i, value in enumerate(points) if value >= IDENTITY_TREE_POINTS] or [max(range(3), key=points.__getitem__)]
    return {'anchor_talents': talents, 'tree_slack': slack,
            'tree_floors': [{'tree': i, 'points': max(0, points[i] - slack), 'anchor': points[i]} for i in trees],
            'tree_caps': [{'tree': i, 'points': points[i] + slack, 'anchor': points[i]} for i in range(3) if i not in trees],
            'forbidden_actions': (extra or {}).get('forbidden_actions', []),
            **({'weapon_style': extra['weapon_style']} if (extra or {}).get('weapon_style') else {})}


def engine(*args, check=False):
    result = subprocess.run([str(ENGINE), *map(str, args)], capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return result


def policy_for(profile):
    """The gear policy file a profile's builds are held to: the arena's, with the items its gear_restrictions (a
    restriction's name or a list of them) refuse added to deny and taken out of allow, and the consumables and enchants they
    refuse added to deny_consumables and deny_enchants.

    A profile's allow_consumables takes those consumables out of deny_consumables: the Flasks of Natural Accuracy,
    Aggression, Precision and Swiftness for builds whose fights are in Mount Hyjal, Hyjal Summit or the Barrow Deeps,
    the only places they give their bonus. Its allow_restrictions names restrictions whose items its gear_restrictions
    refuse no longer (darkmoon: the Darkmoon Faire's rewards, which unobtainable refuses). Its deny_items (item id to
    reason) are items refused for this profile alone, even past allow_restrictions, and its deny_consumables (id to
    reason) consumables refused for it alone. Its allow_items (item id to reason)
    are items admitted past the policy's item level and zone rules (raid loot for a raid build); a restriction still
    refuses them. Its require_items are items
    every build must wear (a PvP build's insignia), and its require_sets set bonuses every build must have (the
    engine's SetRequirement: {"sets": [set ids], "pieces": n})."""
    names = (profile or {}).get('gear_restrictions') or []
    names = [names] if isinstance(names, str) else names
    allowed = sorted({int(i) for i in (profile or {}).get('allow_consumables') or []})
    admitted = list((profile or {}).get('allow_restrictions') or [])
    required = sorted({int(i) for i in (profile or {}).get('require_items') or []})
    denied = sorted({int(i) for i in (profile or {}).get('deny_items') or {}})
    denied_consumables = sorted({int(i) for i in (profile or {}).get('deny_consumables') or {}})
    admitted_items = sorted({int(i) for i in (profile or {}).get('allow_items') or {}})
    sets = (profile or {}).get('require_sets') or []
    if not any((names, allowed, required, denied, denied_consumables, sets, admitted_items)):return POLICY
    name = '+'.join(names + [f'allow_{each}' for each in admitted] + [f'allow_{i}' for i in allowed]
                    + [f'require_{i}' for i in required] + [f'deny_{i}' for i in denied + denied_consumables]
                    + [f'admit_{i}' for i in admitted_items]
                    + [f'set_{"_".join(map(str, s["sets"]))}x{s["pieces"]}' for s in sets])
    policy = json.loads(POLICY.read_text())
    refused = {int(i) for each in names for i in json.loads((RESTRICTIONS / f'{each}.json').read_text())['deny']}
    refused -= {int(i) for each in admitted for i in json.loads((RESTRICTIONS / f'{each}.json').read_text())['deny']}
    refused |= set(denied)
    # allow admits an item past the policy's other rules (a world boss's drop above the item level cap); a
    # restriction still refuses it.
    policy['allow'] = [i for i in sorted(set(policy['allow']) | set(admitted_items)) if i not in refused]
    policy['deny'] = sorted(set(policy['deny']) | refused)
    for field in ('deny_consumables', 'deny_enchants'):
        refused = {int(i) for each in names for i in json.loads((RESTRICTIONS / f'{each}.json').read_text()).get(field, {})}
        policy[field] = sorted(set(policy.get(field) or []) | refused)
    policy['deny_consumables'] = sorted({i for i in policy.get('deny_consumables') or [] if i not in allowed} | set(denied_consumables))
    if required:
        policy['require_items'] = required
    if sets:
        policy['require_sets'] = [{'sets': [int(i) for i in s['sets']], 'pieces': int(s['pieces'])} for s in sets]
    POLICIES.mkdir(parents=True, exist_ok=True)
    # A long list of refused items outgrows a file name (255 bytes); such a name keeps its restrictions and a digest.
    if len(name) > 200:
        name = '+'.join(names) + '+' + hashlib.sha1(name.encode()).hexdigest()[:16]
    path = POLICIES / f'{name}.json'
    path.write_text(json.dumps(policy, indent=1) + '\n')
    return path


def legality(request, policy=POLICY):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as handle:
        json.dump(request, handle);handle.flush()
        result = engine('check', '--request', handle.name, '--policy', policy)
    return json.loads(result.stdout)['problems'] if result.stdout.strip() else [result.stderr.strip()]


def legality_many(requests, policy=POLICY):
    """legality of every request, in one engine process."""
    with tempfile.NamedTemporaryFile('w', suffix='.jsonl') as handle:
        for request in requests:
            handle.write(json.dumps(request) + '\n')
        handle.flush()
        result = engine('check', '--requests', handle.name, '--policy', policy, check=True)
    return [json.loads(line)['problems'] for line in result.stdout.splitlines()]


def catalog_for(request, policy=POLICY):
    with tempfile.NamedTemporaryFile('w', suffix='.json') as handle:
        json.dump(request, handle);handle.flush()
        return json.loads(engine('catalog', '--request', handle.name, '--policy', policy, check=True).stdout)


SLOTS = ['head', 'neck', 'shoulder', 'back', 'chest', 'wrist', 'hands', 'waist', 'legs', 'feet', 'finger1', 'finger2',
         'trinket1', 'trinket2', 'mainhand', 'offhand', 'ranged']


def catalog_slot(slot):
    return {'finger2': 'finger1', 'trinket2': 'trinket1'}.get(slot, slot)


def useful(item):
    """What an item does for a damage build: its stats plus weapon DPS, without armor and resistances, which would swamp
    the comparison, or healing power, which damage builds do not use but which outweighs spell damage on most caster items."""
    stats = {k: v for k, v in (item or {}).get('stats', {}).items()
             if k not in ('Armor', 'BonusArmor', 'HealingPower') and not k.endswith('Resistance')}
    if (item or {}).get('dps'):stats['WeaponDPS'] = item['dps']
    return stats


def projection(reference, stats):
    """How much of the reference's kind of stats an item gives: its stats projected onto the reference's direction."""
    norm = math.sqrt(sum(v * v for v in reference.values()))
    return sum(reference.get(k, 0) * v for k, v in stats.items()) / norm if norm else 0


def replacement(catalog, slot, removed, taken, player, build_stats):
    """The legal item that best replaces the removed one: same kind, most of the removed item's kind of stats, then
    highest item level.

    An item with no useful stats of its own (an on-use trinket, say) is compared with the whole build's stats.
    """
    professions = {player.get('profession1'), player.get('profession2')}
    faction = catalog['faction']
    options = [item for item in catalog['slots'].get(catalog_slot(slot), [])
               if item['id'] not in taken and not item.get('random_suffixes') and not item.get('off_hand_only') == (slot == 'mainhand')
               and (not item.get('profession') or item['profession'] in professions) and item.get('faction', faction) == faction]
    if removed:
        same = [item for item in options if item.get('kind') == removed.get('kind')]
        options = same or options
    reference = useful(removed) or build_stats
    return max(options, key=lambda item: (round(projection(reference, useful(item)), 1), item['ilvl'], -item['id']), default=None)


def trainer_ranks():
    """Map each denied book rank to the trainer's rank its policy reason names: {book id: (trainer id, trainer rank)}."""
    ranks = {}
    for spell, reason in json.loads(POLICY.read_text()).get('deny_spells', {}).items():
        match = re.search(r"the trainer's rank (\d+) is (\d+)", reason)
        if match:ranks[int(spell)] = (int(match[2]), int(match[1]))
    return ranks


def fit_spell_ranks(value, notes=None):
    """Return value (a request, candidate or rotation) with every reference to a denied book rank moved to the trainer's rank."""
    ranks = trainer_ranks()
    def visit(node):
        if isinstance(node, dict):
            spell = node.get('spellId')
            if isinstance(spell, int) and spell in ranks:
                trainer, rank = ranks[spell]
                node = {**node, 'spellId': trainer, **({'rank': rank} if 'rank' in node else {})}
                if notes is not None and f'spell {spell} -> {trainer}' not in notes:notes.append(f'spell {spell} -> {trainer}')
            return {key: visit(child) for key, child in node.items()}
        if isinstance(node, list):return [visit(child) for child in node]
        return node
    return visit(value)


def consumable_ids(player):
    """Every item id among the player's consumables."""
    ids = set()
    for value in (player.get('consumables') or {}).values():
        ids.update(value if isinstance(value, list) else [value])
    return ids


def simulated_dps(request, fights=2000):
    """The request's mean DPS on `fights` fights from seed 1, or None when it does not simulate."""
    request = {**request, 'simOptions': {'iterations': fights, 'randomSeed': '1'}}
    with tempfile.TemporaryDirectory() as folder:
        source, output = Path(folder) / 'request.json', Path(folder) / 'result.json'
        source.write_text(json.dumps(request))
        result = engine('sim', '--request', source, '--output', output, '--threads', 16, '--policy', POLICY)
        data = json.loads(output.read_text()) if output.exists() else {}
    if result.returncode or data.get('error'):return None
    return data['raidMetrics']['dps'].get('avg', 0.0)


def best_enchant(request, index, refused):
    """The legal enchant for the item at `index` that simulates best, or None (no enchant) when none beats that.

    Every enchant the catalog offers for the slot is tried; `refused` is left out."""
    items = request['raid']['parties'][0]['players'][0]['equipment']['items']
    slot = SLOTS[index]
    full = catalog_for(request)
    kind = {'mainhand': 'weapon', 'finger1': None, 'finger2': None, 'trinket1': None, 'trinket2': None}.get(slot, slot)
    if slot == 'offhand':kind = 'shield' if any(e.get('effect_id') for e in full['enchants'].get('shield', [])) else 'weapon'
    options = [entry for entry in full['enchants'].get(kind or '', []) if entry['effect_id'] != refused]
    best, best_dps = None, None
    for entry in [None, *options]:
        trial = copy.deepcopy(request)
        spec = trial['raid']['parties'][0]['players'][0]['equipment']['items'][index]
        spec.pop('enchant', None)
        if entry:spec['enchant'] = entry['effect_id']
        if entry and legality(trial):continue
        dps = simulated_dps(trial)
        if dps is not None and (best_dps is None or dps > best_dps):best, best_dps = entry, dps
    return best


def best_imbue(request, field, refused):
    """The legal stone or oil for `field` (mhImbueId or ohImbueId) that simulates best, or None when none beats none."""
    options = [entry for entry in catalog_for(request)['consumables'].get('imbue', []) if entry['id'] != refused]
    best, best_dps = None, None
    for entry in [None, *options]:
        trial = copy.deepcopy(request)
        consumables = trial['raid']['parties'][0]['players'][0].setdefault('consumables', {})
        consumables.pop(field, None)
        if entry:consumables[field] = entry['id']
        if entry and legality(trial):continue
        dps = simulated_dps(trial)
        if dps is not None and (best_dps is None or dps > best_dps):best, best_dps = entry, dps
    return best


def make_legal(request, notes, policy=POLICY):
    """Replace illegal items and drop illegal enchants and consumables until the engine accepts the player. An illegal
    item in the swap set is taken out of it, so the worn item stays on in that slot when the set is swapped in."""
    player = request['raid']['parties'][0]['players'][0]
    full = None
    # Items in a unique-equipped clash: the catalog does not name their category, so none of them is picked again.
    clashing = set()
    for _ in range(10):
        problems = legality(request, policy)
        if not problems:return
        items = player.setdefault('equipment', {}).setdefault('items', [])
        by_name = {}
        for index, spec in enumerate(items):
            if spec and spec.get('id'):by_name[spec['id']] = index
        if any('unique' in problem for problem in problems):
            # Of two copies, replace the later one.
            seen = set()
            for index, spec in enumerate(items):
                if spec and spec.get('id') in seen:by_name[spec['id']] = index
                if spec:seen.add(spec.get('id'))
        changed = False
        swap = (player.get('itemSwap') or {}).get('items', [])
        for problem in problems:
            match = re.search(r'\((\d+)\)', problem)
            item_id = int(match[1]) if match else None
            if problem.startswith('swap set: ') and item_id is not None:
                for index, spec in enumerate(swap):
                    if spec and spec.get('id') == item_id:
                        swap[index] = {};changed = True
                        notes.append(f'swap set {SLOTS[index]}: removed item {item_id} ({problem.split(": ", 2)[-1]}); '
                                     'the worn item stays on')
                continue
            if item_id in by_name and ('not obtainable' in problem or 'faction' in problem or 'needs' in problem or 'unique' in problem):
                if 'unique' in problem:clashing.update(int(i) for i in re.findall(r'\((\d+)\)', problem))
                index = by_name[item_id];slot = SLOTS[index]
                full = full or catalog_for(request, policy)
                every = {item['id']: item for options in full['slots'].values() for item in options}
                every.update({int(key): item for key, item in full.get('equipped', {}).items()})
                build_stats = {}
                for item in full.get('equipped', {}).values():
                    for stat, value in useful(item).items():
                        if stat != 'WeaponDPS':build_stats[stat] = build_stats.get(stat, 0) + value
                taken = {spec.get('id') for spec in items if spec} | clashing
                choice = replacement(full, slot, every.get(item_id), taken, player, build_stats)
                old = items[index]
                items[index] = {'id': choice['id']} if choice else {}
                if choice and old.get('enchant'):items[index]['enchant'] = old['enchant']
                notes.append(f'{slot}: replaced item {item_id} ({problem.split(": ", 1)[-1]}) with {choice["name"] if choice else "nothing"} ({choice["id"] if choice else 0})')
                changed = True
            elif re.match(r'(mh|oh)ImbueId: .* cannot go on ', problem):
                field = problem.split(':', 1)[0];consumables = player.setdefault('consumables', {})
                refused = consumables.pop(field);changed = True
                choice = best_imbue(request, field, refused)
                if choice:consumables[field] = choice['id']
                notes.append(f'{problem}; ' + (f'replaced with {choice["name"]} ({choice["id"]})' if choice else 'dropped'))
            elif 'cannot go on' in problem or ('enchant' in problem.lower() and item_id is None):
                for index, spec in enumerate(items):
                    if spec and spec.get('enchant') and re.search(rf'\b{spec["enchant"]}\b', problem):
                        refused = spec.pop('enchant');changed = True
                        choice = best_enchant(request, index, refused) if 'not obtainable' in problem else None
                        if choice:spec['enchant'] = choice['effect_id']
                        notes.append(f'{SLOTS[index]}: {problem}; ' + (f'replaced with {choice["name"]} ({choice["effect_id"]})'
                            if choice else 'enchant dropped'))
            elif match and ('consumable' in problem.lower() or 'stack' in problem or 'belongs in' in problem
                            or 'restricted' in problem or item_id in consumable_ids(player)):
                consumables = player.get('consumables', {})
                for field, value in list(consumables.items()):
                    if isinstance(value, list) and item_id in value:
                        consumables[field] = [v for v in value if v != item_id];changed = True
                    elif value == item_id:
                        consumables.pop(field);changed = True
                notes.append(f'dropped consumable: {problem}')
            elif 'cannot be a' in problem:
                notes.append(f'race: {problem}')
        if not changed:
            raise RuntimeError('cannot make legal: ' + '; '.join(problems))
    problems = legality(request, policy)
    if problems:raise RuntimeError('cannot make legal: ' + '; '.join(problems))


def import_presets(only=None):
    commit = upstream_commit()
    index = json.loads((EXPORTS / 'index.json').read_text())
    PROFILES.mkdir(exist_ok=True)
    for row in index:
        stem = row['file'].removesuffix('.json')
        if stem not in KEYS:
            print(f'skip {stem}: no profile key', file=sys.stderr);continue
        key, extra = KEYS[stem]
        if only and key not in only:continue
        record = json.loads((EXPORTS / row['file']).read_text())
        player = record['player'];notes = []
        encounter = copy.deepcopy(record['encounter'])
        if (encounter.get('duration'), encounter.get('durationVariation', 0)) != (ENCOUNTER_SECONDS, ENCOUNTER_VARIATION):
            notes.append(f'encounter: {encounter.get("duration")} s (±{encounter.get("durationVariation", 0)}) preset fight replaced '
                         f'by the standard {ENCOUNTER_SECONDS} s')
            encounter['duration'], encounter['durationVariation'] = ENCOUNTER_SECONDS, ENCOUNTER_VARIATION
        buffs = {'raidBuffs': record['raidBuffs'], 'partyBuffs': record['partyBuffs'], 'individualBuffs': player.pop('buffs', {}),
                 'debuffs': record['debuffs']}
        party = raid.default_party(buffs)
        buffs, dropped = raid.fit(buffs, raid.DEFAULT_SIZE, party, player['class'], candidates.spec_key(player))
        notes += [f'buff dropped to fit the raid: {field}' for field in dropped]
        player['buffs'] = buffs['individualBuffs']
        request = {'raid': {'parties': [{'players': [player], 'buffs': buffs['partyBuffs']}], 'buffs': buffs['raidBuffs'],
                            'debuffs': buffs['debuffs']}, 'encounter': encounter}
        if record.get('tanks'):request['raid']['tanks'] = record['tanks']
        if player.get('itemSwap'):player['enableItemSwap'] = True
        request = fit_spell_ranks(request, notes)
        make_legal(request, notes)
        profile = {
            'key': key, 'label': f'{record["build"]} ({record["family"]})', 'class': player['class'], 'spec': record['spec'],
            'request': request,
            'raid': {'size': raid.DEFAULT_SIZE, 'party': party},
            'identity': identity(player['talentsString'], extra),
            'origin': {'source': 'upstream preset', 'upstream_commit': commit, 'preset': row['file'], 'ui_path': record['uiPath'],
                       'build': record['build'], 'group': record['group'], 'rotation': record['rotationSource'],
                       'gear_preset': record['gearPreset'], 'talents_preset': record['talentsPreset'], 'imported_at': utc_now(),
                       'changes': notes},
            'history': [],
        }
        path = PROFILES / f'{key}.json'
        if path.exists():
            old = json.loads(path.read_text())
            if old.get('history'):
                print(f'{key}: has promoted history; left unchanged (delete it to re-import)', file=sys.stderr);continue
        path.write_text(json.dumps(profile, indent=1) + '\n')
        SNAPSHOT.mkdir(exist_ok=True)
        (SNAPSHOT / row['file']).write_text((EXPORTS / row['file']).read_text())
        print(f'{key}: {len(notes)} change(s)' + ''.join(f'\n   {note}' for note in notes))


def load(key):
    path = PROFILES / f'{key}.json'
    if not path.exists():
        raise SystemExit(f'No profile {key}; see `profiles.py list`')
    return json.loads(path.read_text())


def keys():
    return sorted(path.stem for path in PROFILES.glob('*.json') if path.name != 'gear-policy.json')


def promote(run, chosen=None, note=None):
    """Write a finished run's winner into its profile. chosen, a candidate id or its prefix, promotes that candidate
    instead, for a winner the legality check refuses after the round (note says why and how the replacement scored);
    it must be legal under the profile's policy now."""
    run = Path(run).resolve()
    summary = json.loads((run / 'summary.json').read_text())
    manifest = json.loads((run / 'manifest.json').read_text())
    if not summary.get('complete') or not (run / 'winner-request.json').exists():
        raise SystemExit('The run has no confirmed winner to promote')
    profile = load(manifest['build'])
    winner = json.loads((run / 'winner-request.json').read_text())
    candidate = json.loads((run / 'winner-candidate.json').read_text())
    if chosen:
        if not note:raise SystemExit('Say why the winner is replaced and how the replacement scored (--note)')
        paths = sorted((run / 'evaluations').glob(chosen + '*/candidate.json'))
        if len(paths) != 1:raise SystemExit(f'{len(paths)} candidates match {chosen}')
        start = json.loads((run / 'baseline-candidate.json').read_text())
        candidate = candidates.merge(start, json.loads(paths[0].read_text()))
        winner = candidates.apply(json.loads((run / 'base-request.json').read_text()), candidate)
        problems = legality(winner, policy_for(profile))
        if problems:raise SystemExit('The chosen candidate is not legal: ' + '; '.join(problems))
        chosen = paths[0].parent.name
    # The lineage's first build, which a later round falls back on in slots the gear policy no longer admits.
    profile.setdefault('start_request', profile['request'])
    profile['request'] = {k: v for k, v in winner.items() if k != 'simOptions'}
    if candidate.get('party') is not None:profile['raid']['party'] = candidate['party']
    entry = {'run': str(run), 'promoted_at': utc_now(), 'confirmed_gain': summary.get('confirmed_gain'),
             'winner': summary.get('winner')}
    if chosen:entry.update(confirmed_gain=None, replaced_winner=True, candidate_id=chosen, note=note)
    profile['history'].append(entry)
    (PROFILES / f'{manifest["build"]}.json').write_text(json.dumps(profile, indent=1) + '\n')
    print(f'promoted {run.name} into {manifest["build"]}')


def check(fights):
    """Check that every profile is legal and simulates; compare its DPS with the previous check."""
    previous = json.loads(LAST_CHECK.read_text()) if LAST_CHECK.exists() else {}
    report, failed = {'upstream_commit': upstream_commit(), 'checked_at': utc_now(), 'profiles': {}}, []
    for key in keys():
        profile = load(key)
        request, policy = copy.deepcopy(profile['request']), policy_for(profile)
        problems = legality(request, policy)
        row = {'problems': problems}
        if not problems:
            request['simOptions'] = {'iterations': fights, 'randomSeed': '1'}
            with tempfile.TemporaryDirectory() as folder:
                source, output = Path(folder) / 'request.json', Path(folder) / 'result.json'
                source.write_text(json.dumps(request))
                result = engine('sim', '--request', source, '--output', output, '--threads', 16, '--policy', policy)
                data = json.loads(output.read_text()) if output.exists() else {}
            if result.returncode or data.get('error'):
                row['problems'] = [str(data.get('error') or result.stderr.strip()[-500:])]
            else:
                row['dps'] = data['raidMetrics']['dps'].get('avg', 0.0)
                row['warnings'] = (data.get('rotationStats') or {}).get('warnings', [])
        old = previous.get('profiles', {}).get(key, {}).get('dps')
        line = f'{key:32} '
        if row['problems']:
            failed.append(key);line += 'FAILS: ' + '; '.join(row['problems'])
        else:
            line += f'{row["dps"]:8.1f} DPS'
            if old:line += f'  {row["dps"] - old:+7.1f} since {previous.get("upstream_commit", "?")[:10]}'
        print(line)
        report['profiles'][key] = row
    if failed:
        # The previous check stays the reference until every profile passes again.
        raise SystemExit(f'{len(failed)} profile(s) fail: {", ".join(failed)}')
    LAST_CHECK.parent.mkdir(exist_ok=True)
    LAST_CHECK.write_text(json.dumps(report, indent=1) + '\n')


def upstream_commit():
    return subprocess.run(['git', '-C', str(ROOT / 'upstream'), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()


def preset_sections(record):
    """The parts of an exported preset a profile takes over, by name."""
    player = dict(record['player'])
    sections = {name: player.pop(name, None) for name in ('talentsString', 'rotation', 'equipment', 'consumables', 'race',
                                                           'professions', 'buffs')}
    player.pop('name', None);player.pop('class', None)
    sections['class options'] = player
    for name in ('raidBuffs', 'partyBuffs', 'debuffs', 'encounter'):
        sections[name] = record.get(name)
    sections['rotation preset'] = record.get('rotationPreset')
    return sections


def section_detail(name, old, new):
    if name == 'equipment':
        olds, news = (old or {}).get('items', []), (new or {}).get('items', [])
        changed = [f'{SLOTS[i] if i < len(SLOTS) else i}: {json.dumps(a)} -> {json.dumps(b)}'
                   for i, (a, b) in enumerate(zip(olds + [{}] * (17 - len(olds)), news + [{}] * (17 - len(news)))) if a != b]
        return '; '.join(changed)
    if name == 'rotation':
        return f'{len((old or {}).get("priorityList", []))} -> {len((new or {}).get("priorityList", []))} actions'
    if isinstance(old, dict) and isinstance(new, dict):
        keys_ = sorted(set(old) | set(new))
        return '; '.join(f'{k}: {json.dumps(old.get(k))} -> {json.dumps(new.get(k))}' for k in keys_ if old.get(k) != new.get(k))
    return f'{json.dumps(old)} -> {json.dumps(new)}'


def drift(directory, accept):
    """Report how upstream's presets changed against the ones the profiles came from."""
    directory = Path(directory)
    index = {row['file']: row for row in json.loads((directory / 'index.json').read_text())}
    by_file = {}
    for key in keys():
        # A profile made from an arena winner rather than an upstream preset has no preset to follow.
        if preset := load(key)['origin'].get('preset'):
            by_file.setdefault(preset, []).append(key)
    changed = 0
    for file, profile_keys in sorted(by_file.items()):
        if file not in index:
            print(f'{", ".join(profile_keys)}: upstream no longer exports {file}');changed += 1;continue
        if not (SNAPSHOT / file).exists():
            print(f'{", ".join(profile_keys)}: no reference copy of {file}; accept to record one');changed += 1;continue
        old, new = (preset_sections(json.loads(path.read_text())) for path in (SNAPSHOT / file, directory / file))
        diffs = [(name, section_detail(name, old[name], new[name])) for name in old if old[name] != new.get(name)]
        if diffs:
            changed += 1
            promoted = any(load(key)['history'] for key in profile_keys)
            print(f'{", ".join(profile_keys)} ({file}){" — has promoted arena winners" if promoted else ""}:')
            for name, detail in diffs:print(f'   {name}: {detail[:600]}')
    mapped = {f'{stem}.json' for stem in KEYS}
    for file in sorted(set(index) - mapped):
        print(f'new upstream build without a profile: {file} ({index[file]["spec"]} {index[file]["build"]})');changed += 1
    if not changed:print('No upstream preset changes for any profile.')
    if accept:
        SNAPSHOT.mkdir(exist_ok=True)
        for file in by_file:
            if file in index:(SNAPSHOT / file).write_text((directory / file).read_text())
        print(f'Reference presets updated from {directory}')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    imp = sub.add_parser('import');imp.add_argument('--only', action='append')
    sub.add_parser('list')
    pro = sub.add_parser('promote');pro.add_argument('run')
    pro.add_argument('--candidate', help='promote this candidate (id or prefix) instead of a winner refused after the round')
    pro.add_argument('--note', help='with --candidate: why, and how the replacement scored')
    chk = sub.add_parser('check');chk.add_argument('--fights', type=int, default=1000)
    dri = sub.add_parser('drift');dri.add_argument('directory');dri.add_argument('--accept', action='store_true')
    args = parser.parse_args()
    if args.command == 'import':import_presets(args.only)
    elif args.command == 'check':check(args.fights)
    elif args.command == 'drift':drift(args.directory, args.accept)
    elif args.command == 'list':
        for key in keys():
            p = load(key);print(f'{key:32} {p["label"]:40} {p["request"]["raid"]["parties"][0]["players"][0]["talentsString"]}')
    else:promote(args.run, args.candidate, args.note)


if __name__ == '__main__':
    main()
