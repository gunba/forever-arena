"""The parts of a build an agent may change, and how they map onto a simulator request.

A candidate is a JSON object with any of these fields; a missing field keeps the starting build's value:

    rotation     the native APL (`type: TypeAPL`)
    waits        how long the GCD waits for a spell instead of the engine's 0.4 s queue window, each
                 {spell: ActionID, seconds} or {spell, value: APLValue}; the engine writes them into the rotation as
                 standard conditions (engine/waits.go), so builds play the same in the web sim
    talents      talent string ('5-005355251152205-5')
    race         'RaceOrc', ...
    professions  two profession names, e.g. ['Engineering', 'Blacksmithing']
    equipment    17 slots, each {} or {id, enchant?, randomSuffix?}
    itemSwap     the swap set an APL's itemSwap action equips: 17 slots like equipment, empty for none
    consumables  a ConsumesSpec in protojson (flaskId, foodId, elixirIds, extraIds, potions, ...)
    buffs        {raidBuffs, partyBuffs, individualBuffs, debuffs}, each in protojson
    party        the 4 other members of the player's party, as class names
    options      the class options this build may set (pet, ammo, armor, imbue, ...)
    label, hypothesis   free text

The encounter, the raid's size, distance, reaction time and simulation options are the scenario: fixed.
"""
import copy
import json

FIELDS = ('rotation', 'waits', 'talents', 'race', 'professions', 'equipment', 'itemSwap', 'consumables', 'buffs', 'party',
          'options')
# Values of fields a candidate from an older run may not have.
DEFAULTS = {'itemSwap': [], 'waits': []}
# The request's top-level field the engine reads the waits from (engine/waits.go).
WAITS_KEY = 'arenaWaits'
ACTION_KEYS = ('spellId', 'itemId', 'otherId')
METADATA = ('label', 'hypothesis')
SLOTS = 17
PROFESSIONS = ('Alchemy', 'Blacksmithing', 'Enchanting', 'Engineering', 'Herbalism', 'Leatherworking', 'Mining', 'Skinning',
               'Tailoring')
# Class options an agent may set. Everything else in a spec's options describes the scenario (pet uptime,
# starting rage, proc rates, targets) and stays fixed.
OPTION_FIELDS = {
    'ClassHunter': ('quiverBonus', 'ammo', 'petType', 'cobraReflexes', 'petAttackSpeed'),
    'ClassMage': ('defaultMageArmor',),
    'ClassWarlock': ('summon', 'armor', 'curseOptions', 'sacrificedDemon'),
    'ClassWarrior': ('defaultStance', 'useBattleShout'),
    'ClassPriest': ('armor', 'useShadowfiend', 'preShadowform'),
    'ClassShaman': ('imbueMh', 'imbueMhSwap'),
}
SPEC_KEYS = ('balanceDruid', 'feralCatDruid', 'feralBearDruid', 'restorationDruid', 'hunter', 'mage', 'holyPaladin',
             'protectionPaladin', 'retributionPaladin', 'dpsPriest', 'healerPriest', 'rogue', 'elementalShaman',
             'enhancementShaman', 'restorationShaman', 'warlock', 'dpsWarrior', 'protectionWarrior')
BUFF_SECTIONS = ('raidBuffs', 'partyBuffs', 'individualBuffs', 'debuffs')


def spec_key(player):
    for key in SPEC_KEYS:
        if key in player:return key
    raise ValueError('The request names no spec')


def class_options(player):
    return player.get(spec_key(player), {}).get('options', {}).get('classOptions', {})


def from_request(request, party):
    """The candidate describing a request's first player."""
    raid = request['raid'];player = raid['parties'][0]['players'][0]
    allowed = OPTION_FIELDS.get(player['class'], ())
    return {
        'rotation': player['rotation'],
        'waits': normalize_waits(request.get(WAITS_KEY, [])),
        'talents': player.get('talentsString', ''),
        'race': player['race'],
        'professions': [p for p in (player.get('profession1'), player.get('profession2')) if p and p != 'ProfessionUnknown'],
        'equipment': normalize_equipment(player.get('equipment', {}).get('items', [])),
        'itemSwap': normalize_swap(player.get('itemSwap', {}).get('items', [])),
        'consumables': normalize_consumables(player.get('consumables', {})),
        'buffs': normalize_buffs({'raidBuffs': raid.get('buffs', {}), 'partyBuffs': raid['parties'][0].get('buffs', {}),
                                  'individualBuffs': player.get('buffs', {}), 'debuffs': raid.get('debuffs', {})}),
        'party': sorted(party),
        'options': {k: v for k, v in class_options(player).items() if k in allowed},
    }


def normalize_equipment(items):
    if not isinstance(items, list) or len(items) > SLOTS:
        raise ValueError(f'equipment must list at most {SLOTS} slots')
    out = []
    for slot in list(items) + [{}] * (SLOTS - len(items)):
        if slot in (None, 0):slot = {}
        if isinstance(slot, int):slot = {'id': slot}
        if not isinstance(slot, dict) or set(slot) - {'id', 'enchant', 'randomSuffix'}:
            raise ValueError('each equipment slot is {} or {id, enchant?, randomSuffix?}')
        if any(type(value) is not int or value < 0 for value in slot.values()):
            raise ValueError('equipment ids, enchants and random suffixes are non-negative integers')
        out.append({k: v for k, v in slot.items() if v} if slot.get('id') else {})
    return out


def normalize_waits(waits):
    """Waits as {spell, seconds} or {spell, value}, one per spell. A spell is an ActionID: one of spellId, itemId or
    otherId, and a tag when the wait is for one tagged variant."""
    if not isinstance(waits, list):raise ValueError('waits must be a list of {spell, seconds} or {spell, value}')
    out, seen = [], set()
    for wait in waits:
        if not isinstance(wait, dict) or set(wait) - {'spell', 'seconds', 'value'} or not isinstance(wait.get('spell'), dict):
            raise ValueError('each wait is {"spell": {"spellId": ..}, "seconds": ..} or {"spell": .., "value": {APL value}}')
        spell = wait['spell']
        if set(spell) - set(ACTION_KEYS) - {'tag'} or sum(key in spell for key in ACTION_KEYS) != 1:
            raise ValueError('a wait\'s spell names one of spellId, itemId or otherId, and optionally a tag')
        if ('seconds' in wait) == ('value' in wait):raise ValueError('give each wait seconds or a value, not both')
        if 'seconds' in wait:
            seconds = wait['seconds']
            if type(seconds) not in (int, float) or not 0 <= seconds <= 30:raise ValueError('wait seconds must be 0-30')
        elif not isinstance(wait['value'], dict):
            raise ValueError('a wait\'s value is an APL value object, read as seconds')
        key = json.dumps(spell, sort_keys=True)
        if key in seen:raise ValueError(f'two waits for {key}')
        seen.add(key);out.append({k: wait[k] for k in ('spell', 'seconds', 'value') if k in wait})
    return out


def prune_waits(candidate):
    """The candidate's waits whose spell still has a top-level cast entry in its rotation, for after entries are removed."""
    def same(entry, spell):
        return all(entry.get(key) == spell.get(key) for key in ACTION_KEYS) and ('tag' not in spell or entry.get('tag') == spell['tag'])
    entries = [item['action']['castSpell']['spellId'] for item in candidate['rotation'].get('priorityList', [])
               if not item.get('hide') and 'castSpell' in item.get('action', {}) and 'spellId' in item['action']['castSpell']]
    return [wait for wait in candidate.get('waits') or [] if any(same(entry, wait['spell']) for entry in entries)]


def normalize_swap(items):
    """A swap set in the equipment's form, or [] when it equips nothing."""
    out = normalize_equipment(items)
    return out if any(out) else []


def normalize_consumables(consumables):
    if not isinstance(consumables, dict):raise ValueError('consumables must be a ConsumesSpec object')
    out = {}
    for key, value in consumables.items():
        if isinstance(value, list):
            if any(type(v) is not int for v in value):raise ValueError(f'consumables.{key} must list integer ids')
            values = sorted(set(v for v in value if v))
            if values:out[key] = values
        elif type(value) is int:
            if value:out[key] = value
        else:
            raise ValueError(f'consumables.{key} must be an integer id or a list of ids')
    return dict(sorted(out.items()))


def normalize_buffs(buffs):
    if not isinstance(buffs, dict) or set(buffs) - set(BUFF_SECTIONS):
        raise ValueError(f'buffs must be an object with {", ".join(BUFF_SECTIONS)}')
    out = {}
    for section in BUFF_SECTIONS:
        values = buffs.get(section) or {}
        if not isinstance(values, dict):raise ValueError(f'buffs.{section} must be an object')
        kept = {}
        for key, value in values.items():
            if value in (False, 0, '', None, 'TristateEffectMissing'):continue
            if not isinstance(value, (bool, int, float, str)):raise ValueError(f'buffs.{section}.{key} must be a value')
            kept[key] = value
        out[section] = dict(sorted(kept.items()))
    return out


def apply(base, candidate):
    """Return the base request with the candidate's choices written in."""
    request = copy.deepcopy(base);raid = request['raid'];party = raid['parties'][0];player = party['players'][0]
    player['rotation'] = candidate['rotation']
    if candidate.get('waits'):request[WAITS_KEY] = candidate['waits']
    else:request.pop(WAITS_KEY, None)
    player['talentsString'] = candidate['talents']
    player['race'] = candidate['race']
    professions = list(candidate['professions']) + ['ProfessionUnknown'] * 2
    player['profession1'], player['profession2'] = professions[:2]
    player['equipment'] = {'items': candidate['equipment']}
    if candidate.get('itemSwap'):player['itemSwap'], player['enableItemSwap'] = {'items': candidate['itemSwap']}, True
    else:player.pop('itemSwap', None);player.pop('enableItemSwap', None)
    player['consumables'] = candidate['consumables']
    raid['buffs'] = candidate['buffs']['raidBuffs'];party['buffs'] = candidate['buffs']['partyBuffs']
    player['buffs'] = candidate['buffs']['individualBuffs'];raid['debuffs'] = candidate['buffs']['debuffs']
    key = spec_key(player)
    options = player.setdefault(key, {}).setdefault('options', {}).setdefault('classOptions', {})
    for field in OPTION_FIELDS.get(player['class'], ()):
        options.pop(field, None)
    options.update(candidate['options'])
    return request


def merge(baseline, candidate):
    """Fill a candidate's missing fields from the baseline and normalize every field."""
    if not isinstance(candidate, dict):raise ValueError('A candidate is a JSON object')
    unknown = set(candidate) - set(FIELDS) - set(METADATA)
    if unknown:raise ValueError(f'Unknown candidate fields: {", ".join(sorted(unknown))}. Allowed: {", ".join(FIELDS + METADATA)}')
    result = {field: copy.deepcopy(candidate.get(field, baseline.get(field, DEFAULTS.get(field)))) for field in FIELDS}
    if not isinstance(result['talents'], str):raise ValueError('talents must be a string')
    if not isinstance(result['race'], str) or not result['race'].startswith('Race'):raise ValueError("race is a name such as 'RaceOrc'")
    professions = result['professions']
    if not isinstance(professions, list) or len(professions) > 2 or any(p not in PROFESSIONS for p in professions):
        raise ValueError(f'professions lists up to two of {", ".join(PROFESSIONS)}')
    if len(set(professions)) != len(professions):raise ValueError('the two professions must differ')
    result['equipment'] = normalize_equipment(result['equipment'])
    result['itemSwap'] = normalize_swap(result['itemSwap'])
    result['waits'] = normalize_waits(result['waits'])
    result['consumables'] = normalize_consumables(result['consumables'])
    if 'buffs' in candidate:
        # A partial buffs object changes only the sections it names.
        merged = copy.deepcopy(baseline['buffs']);merged.update(candidate['buffs']);result['buffs'] = merged
    result['buffs'] = normalize_buffs(result['buffs'])
    party = result['party']
    if not isinstance(party, list) or any(not isinstance(member, str) for member in party):
        raise ValueError('party lists class names such as "Shaman"')
    result['party'] = sorted(party)
    if not isinstance(result['options'], dict):raise ValueError('options must be an object')
    return result


def identity_text(candidate):
    # A field at its default is left out, so candidates keep their identities when a field is added.
    return json.dumps({field: candidate.get(field, DEFAULTS.get(field)) for field in FIELDS
                       if field not in DEFAULTS or candidate.get(field, DEFAULTS[field]) != DEFAULTS[field]},
                      sort_keys=True, separators=(',', ':'), allow_nan=False)
