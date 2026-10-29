"""The raid around the simulated player: who is in it, and which buffs and debuffs they can provide.

WoWSims simulates only the player; the rest of the raid is the buffs and debuffs the request switches on. A profile
sets the raid's size and the player's party (up to four others). Who else is in the raid is free: any mix of
classes, as both factions can play every class in Forever. What binds is that every buff and debuff must have
someone to provide it:

- Each member provides one choice from each of their exclusive groups: a Paladin gives one Greater Blessing and
  keeps one aura and one judgement up; a Warlock keeps one curse; a Shaman drops one totem of each element; a
  Hunter has one pet, aspect and sting; a Druid is in one form. Providers beyond the party count against the raid's
  size.
- Effects that reach only the caster's party in the game need the provider in the player's party, including those
  WoWSims files under raid buffs (PARTY_SCOPE): Battle Shout, the totems, Trueshot Aura, Furious Howl, Leader of the
  Pack, Moonkin Aura, Aspect of the Wild and the resistance auras. Darkspear and Admiral's Hat need someone in the
  party to carry them.

So the party's four places are the real trade-off.
"""

DEFAULT_SIZE = 20

# field: (provider, exclusive group or None, role within the group or None)
# A group's members each provide one role; roles default to the field, so two fields of a group need two members.
RAID_BUFFS = {
    'arcaneBrilliance': ('Mage', None, None),
    'prayerOfSpirit': ('Priest', 'priest_spec', 'discipline'),
    'giftOfTheWild': ('Druid', None, None),
    'prayerOfFortitude': ('Priest', None, None),
    'prayerOfShadowProtection': ('Priest', None, None),
    'fireResistanceAura': ('Paladin', 'paladin_aura', None),
    'frostResistanceAura': ('Paladin', 'paladin_aura', None),
    'shadowResistanceAura': ('Paladin', 'paladin_aura', None),
    'fireResistanceTotem': ('Shaman', 'shaman_water', None),
    'frostResistanceTotem': ('Shaman', 'shaman_fire', None),
    'natureResistanceTotem': ('Shaman', 'shaman_air', None),
    'strengthOfEarthTotem': ('Shaman', 'shaman_earth', None),
    'graceOfAirTotem': ('Shaman', 'shaman_air', None),
    'windfuryTotem': ('Shaman', 'shaman_air', None),
    'flametongueTotem': ('Shaman', 'shaman_fire', None),
    'battleShout': ('Warrior', None, None),
    'trueshotAura': ('Hunter', 'hunter_spec', 'marksmanship'),
    'furiousHowl': ('Hunter', 'hunter_pet', 'wolf'),
    'aspectOfTheWild': ('Hunter', 'hunter_aspect', None),
    'leaderOfThePack': ('Druid', 'druid_spec', 'feral'),
    'moonkinAura': ('Druid', 'druid_spec', 'balance'),
}
PARTY_BUFFS = {
    'bloodPact': ('Warlock', 'warlock_pet', 'imp'),
    'devotionAura': ('Paladin', 'paladin_aura', None),
    'retributionAura': ('Paladin', 'paladin_aura', None),
    'concentrationAura': ('Paladin', 'paladin_aura', None),
    'manaSpringTotem': ('Shaman', 'shaman_water', None),
    'stoneskinTotem': ('Shaman', 'shaman_earth', None),
    'manaTideTotems': ('Shaman', None, None),
    'darkInspiration': ('Priest', 'priest_spec', 'shadow'),
    'darkspear': ('item', None, None),
    'admiralsHat': ('item', None, None),
    'atieshMage': ('unavailable', None, None),
    'atieshWarlock': ('unavailable', None, None),
    'atieshDruid': ('unavailable', None, None),
    'atieshPriest': ('unavailable', None, None),
}
INDIVIDUAL_BUFFS = {
    'greaterBlessingOfKings': ('Paladin', 'paladin_blessing', None),
    'greaterBlessingOfMight': ('Paladin', 'paladin_blessing', None),
    'greaterBlessingOfWisdom': ('Paladin', 'paladin_blessing', None),
    'greaterBlessingOfSalvation': ('Paladin', 'paladin_blessing', None),
    'greaterBlessingOfLight': ('Paladin', 'paladin_blessing', None),
    'innervates': ('Druid', None, None),
    'powerInfusions': ('Priest', 'priest_spec', 'discipline'),
    'thorns': ('Druid', None, None),
}
DEBUFFS = {
    'huntersMark': ('Hunter', None, None),
    'judgementOfTheCrusader': ('Paladin', 'paladin_judgement', None),
    'judgementOfLight': ('Paladin', 'paladin_judgement', None),
    'judgementOfWisdom': ('Paladin', 'paladin_judgement', None),
    'curseOfElements': ('Warlock', 'warlock_curse', None),
    'curseOfRecklessness': ('Warlock', 'warlock_curse', None),
    'curseOfWeakness': ('Warlock', 'warlock_curse', None),
    'faerieFire': ('Druid', None, None),
    'exposeArmor': ('Rogue', None, None),
    'sunderArmor': ('Warrior', None, None),
    'giftOfArthas': ('item', None, None),
    'demoralizingRoar': ('Druid', 'druid_spec', 'feral'),
    'demoralizingShout': ('Warrior', None, None),
    'thunderClap': ('Warrior', None, None),
    'insectSwarm': ('Druid', 'druid_spec', 'balance'),
    'scorpidSting': ('Hunter', 'hunter_sting', None),
    'hexOfWeakness': ('Priest', None, None),
    'demoralizingScreech': ('Hunter', 'hunter_pet', 'bat'),
    'dustCloud': ('item', None, None),
    'armorShatter': ('item', None, None),
    'vindication': ('Paladin', 'paladin_spec', 'retribution'),
    'thunderfury': ('unavailable', None, None),
}
# Raid buffs in WoWSims's terms that reach only the caster's party in the game.
PARTY_SCOPE = {'battleShout', 'trueshotAura', 'furiousHowl', 'aspectOfTheWild', 'leaderOfThePack', 'moonkinAura',
               'strengthOfEarthTotem', 'graceOfAirTotem', 'windfuryTotem', 'flametongueTotem', 'fireResistanceTotem',
               'frostResistanceTotem', 'natureResistanceTotem', 'fireResistanceAura', 'frostResistanceAura',
               'shadowResistanceAura'}
SECTIONS = {'raidBuffs': RAID_BUFFS, 'partyBuffs': PARTY_BUFFS, 'individualBuffs': INDIVIDUAL_BUFFS, 'debuffs': DEBUFFS}
COUNTED = {'manaTideTotems', 'innervates', 'powerInfusions', 'darkInspiration'}
GROUP_LABELS = {
    'paladin_blessing': 'Greater Blessing', 'paladin_aura': 'aura', 'paladin_judgement': 'judgement', 'paladin_spec': 'talent spec',
    'warlock_curse': 'curse', 'warlock_pet': 'demon', 'shaman_earth': 'earth totem', 'shaman_air': 'air totem',
    'shaman_fire': 'fire totem', 'shaman_water': 'water totem', 'hunter_pet': 'pet', 'hunter_aspect': 'aspect',
    'hunter_sting': 'sting', 'hunter_spec': 'talent spec', 'druid_spec': 'form', 'priest_spec': 'talent spec',
}


def active(value):
    """Whether a protojson buff value asks for the buff (booleans, counts and tristate enums)."""
    if isinstance(value, bool):return value
    if isinstance(value, (int, float)):return value > 0
    if isinstance(value, str):return value not in ('', 'TristateEffectMissing')
    return False


def chosen(buffs):
    """Yield (section, field, value) for every buff or debuff the request asks for."""
    for section, rules in SECTIONS.items():
        for field, value in (buffs.get(section) or {}).items():
            if field in rules and active(value):
                yield section, field, value


def size_of(raid):
    """The raid's size from a profile's or run's raid setting: a size, or an older run's fixed roster."""
    if isinstance(raid, dict):return sum(raid.values()) + 1
    return int(raid or DEFAULT_SIZE)


def party_scope(section, field):
    return section == 'partyBuffs' or field in PARTY_SCOPE


def _check(buffs, size, party):
    """Return (problems, overflow): the reasons, and how many choices beyond what the raid can provide they add up to."""
    size = size_of(size)
    problems, overflow = [], 0
    party_count = {}
    for member in party:
        party_count[member] = party_count.get(member, 0) + 1
    if len(party) > 4:
        problems.append(f'A party holds the player and 4 others, not {len(party)}')
    needed = {}  # class -> members the chosen buffs need in the whole raid
    groups = {}
    for section, field, value in chosen(buffs):
        provider, group, role = SECTIONS[section][field]
        in_party = party_scope(section, field)
        if provider == 'unavailable':
            problems.append(f'{field} needs a legendary item nobody can have yet');overflow += 1
            continue
        if provider == 'item':
            if in_party and not party:
                problems.append(f'{field} needs someone in your party to carry it, and the party is empty');overflow += 1
            continue
        if in_party and party_count.get(provider, 0) < 1:
            problems.append(f'{field} reaches only its caster\'s party: it needs a {provider} in your party');overflow += 1
            continue
        count = int(value) if field in COUNTED and isinstance(value, (int, float)) else 1
        if in_party and count > party_count.get(provider, 0):
            problems.append(f'{field} asks for {count} but your party has {party_count.get(provider, 0)} {provider}s');overflow += 1
        needed[provider] = max(needed.get(provider, 1), count)
        if group:
            entry = groups.setdefault((provider, group), {'roles': {}, 'party_roles': set()})
            entry['roles'].setdefault(role or field, []).append(field)
            if in_party:entry['party_roles'].add(role or field)
    for (provider, group), entry in groups.items():
        needed[provider] = max(needed.get(provider, 1), len(entry['roles']))
        in_party = party_count.get(provider, 0)
        if len(entry['party_roles']) > in_party:
            problems.append(f'Your party needs {len(entry["party_roles"])} {provider}s for its {GROUP_LABELS.get(group, group)}s '
                            f'(each provides one) but has {in_party}')
            overflow += len(entry['party_roles']) - in_party
    members = sum(max(count, party_count.get(cls, 0)) for cls, count in needed.items())
    members += sum(count for cls, count in party_count.items() if cls not in needed)
    if members > size - 1:
        problems.append(f'The chosen buffs need {members} other players but a {size}-player raid has {size - 1}')
        overflow += members - (size - 1)
    return problems, overflow


def validate(buffs, size, party, player_class=None):
    """Return the reasons the raid cannot provide the chosen buffs."""
    return _check(buffs, size, party)[0]


def fit(buffs, size, party, player_class=None):
    """Drop chosen buffs, last listed first, until the raid can provide the rest. Returns (buffs, dropped)."""
    import copy
    buffs = copy.deepcopy(buffs);dropped = []
    while True:
        problems, overflow = _check(buffs, size, party)
        if not problems:return buffs, dropped
        for section, field, _ in reversed(list(chosen(buffs))):
            trial = copy.deepcopy(buffs);trial[section].pop(field)
            if _check(trial, size, party)[1] < overflow:
                buffs = trial;dropped.append(field);break
        else:
            raise ValueError('cannot fit the buffs to the raid: ' + '; '.join(problems))


def default_party(buffs, size=DEFAULT_SIZE):
    """The smallest party (up to 4 others) that provides the party-only buffs already chosen, one member per role."""
    party = []
    need = {}
    for section, field, _ in chosen(buffs):
        provider, group, role = SECTIONS[section][field]
        if provider in ('item', 'unavailable') or not party_scope(section, field):continue
        need.setdefault(provider, {}).setdefault(group or field, set()).add(role or field)
    for provider, by_group in need.items():
        count = max((len(roles) if group in GROUP_LABELS else 1) for group, roles in by_group.items())
        party += [provider] * count
    if not party and any(SECTIONS[s][f][0] == 'item' and party_scope(s, f) for s, f, _ in chosen(buffs)):
        party = ['Warrior']
    return party[:4]


def describe(size, party):
    size = size_of(size)
    return (f'A {size}-player raid; who else is in it is up to you (any classes; both factions play every class). Your party: '
            f'{", ".join(party) or "nobody chosen yet"} (up to 4 others). Each buff or debuff needs someone to provide it; each '
            'Paladin gives one Greater Blessing, one aura and one judgement; each Warlock one curse and one demon; each Shaman one '
            'totem of each element; each Hunter one pet, aspect and sting; each Druid one form. Effects that reach only the '
            'caster\'s party need the provider in your party: Battle Shout, totems, Trueshot Aura, Furious Howl, Leader of the '
            'Pack, Moonkin Aura, Aspect of the Wild, paladin auras, Blood Pact, Mana Spring, Dark Inspiration, and someone '
            'carrying Darkspear or Admiral\'s Hat. `./sim buffs` lists the rules.')
