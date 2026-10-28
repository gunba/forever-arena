"""The raid around the simulated player: who is in it, and which buffs and debuffs they can provide.

A profile names the rest of the raid (its roster) and the four other members of the player's party. Every buff
and debuff the request asks for must have someone to provide it, and each member provides only one choice from
each of their exclusive groups: a Paladin gives one Greater Blessing, keeps one aura and one judgement up; a
Warlock keeps one curse; a Shaman drops one totem of each element; a Hunter has one pet; a Druid is in one
form. Party buffs need the provider in the player's party. So choosing buffs means choosing how the raid's
members spend their slots, which is a real trade-off rather than a list to switch on.
"""

ROSTER_20 = {'Warrior': 4, 'Rogue': 2, 'Hunter': 2, 'Mage': 2, 'Warlock': 2, 'Priest': 2, 'Druid': 2, 'Paladin': 2, 'Shaman': 1}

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


def _check(buffs, roster, party):
    """Return (problems, overflow): the reasons, and how many choices over the raid's capacity they add up to."""
    problems, overflow = [], 0
    party_count = {}
    for member in party:
        party_count[member] = party_count.get(member, 0) + 1
    for member, count in party_count.items():
        if count > roster.get(member, 0):
            problems.append(f'The party has {count} {member}s but the raid only has {roster.get(member, 0)}')
    if len(party) > 4:
        problems.append(f'A party holds the player and 4 others, not {len(party)}')
    groups = {}
    for section, field, value in chosen(buffs):
        provider, group, role = SECTIONS[section][field]
        if provider == 'unavailable':
            problems.append(f'{field} needs a legendary item nobody can have yet');overflow += 1
            continue
        if provider == 'item':
            continue
        available = party_count.get(provider, 0) if section == 'partyBuffs' else roster.get(provider, 0)
        where = 'the party' if section == 'partyBuffs' else 'the raid'
        if available < 1:
            problems.append(f'{field} needs a {provider} in {where}, which has none');overflow += 1
            continue
        if field in COUNTED and isinstance(value, (int, float)) and value > available:
            problems.append(f'{field} asks for {value} but {where} has {available} {provider}s');overflow += 1
        if group:
            entry = groups.setdefault(group, {'provider': provider, 'roles': {}, 'party_roles': set()})
            entry['roles'].setdefault(role or field, []).append(field)
            if section == 'partyBuffs':entry['party_roles'].add(role or field)
    for group, entry in groups.items():
        capacity = roster.get(entry['provider'], 0)
        if len(entry['roles']) > capacity:
            names = ', '.join(sorted(field for fields in entry['roles'].values() for field in fields))
            problems.append(f'{names}: each {entry["provider"]} provides one {GROUP_LABELS.get(group, group)}, and the raid has {capacity}')
            overflow += len(entry['roles']) - capacity
        in_party = party_count.get(entry['provider'], 0)
        if len(entry['party_roles']) > in_party:
            problems.append(f'The party needs {len(entry["party_roles"])} {entry["provider"]}s for its {GROUP_LABELS.get(group, group)}s but has {in_party}')
            overflow += len(entry['party_roles']) - in_party
    return problems, overflow


def validate(buffs, roster, party, player_class=None):
    """Return the reasons the chosen buffs need more of the raid than it has."""
    return _check(buffs, roster, party)[0]


def fit(buffs, roster, party, player_class=None):
    """Drop chosen buffs, last listed first, until the raid can provide the rest. Returns (buffs, dropped)."""
    import copy
    buffs = copy.deepcopy(buffs);dropped = []
    while True:
        problems, overflow = _check(buffs, roster, party)
        if not problems:return buffs, dropped
        for section, field, _ in reversed(list(chosen(buffs))):
            trial = copy.deepcopy(buffs);trial[section].pop(field)
            if _check(trial, roster, party)[1] < overflow:
                buffs = trial;dropped.append(field);break
        else:
            raise ValueError('cannot fit the buffs to the raid: ' + '; '.join(problems))


def default_party(buffs, roster):
    """The smallest party (up to 4 others) that provides the party buffs already chosen."""
    party = []
    for section, field, _ in chosen(buffs):
        if section != 'partyBuffs':continue
        provider = PARTY_BUFFS[field][0]
        if provider in roster and provider not in party and len(party) < 4:party.append(provider)
    return party


def describe(roster, party):
    members = ', '.join(f'{count} {name}{"s" if count > 1 else ""}' for name, count in roster.items())
    return (f'The rest of the raid: {members}. Your party: {", ".join(party) or "nobody chosen yet"} (up to 4 others from the raid). '
            'Each buff or debuff needs someone to provide it; each Paladin gives one Greater Blessing, one aura and one '
            'judgement; each Warlock one curse and one demon; each Shaman one totem of each element; each Hunter one pet, '
            'aspect and sting; each Druid one form; party buffs need the provider in your party. `./sim buffs` lists the rules.')
