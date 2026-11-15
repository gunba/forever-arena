"""The raid around the simulated player: the buffs and debuffs a request may switch on.

WoWSims simulates only the player; the rest of the raid is the buffs and debuffs the request switches on, and the
simulator itself resolves which of them stack. The arena adds no limit of its own on that choice: any combination
WoWSims accepts is allowed, except effects that need a legendary nobody can have yet and ranks taught by books from
raids that are not open. The tables below name each
buff's usual provider, for describing a build. A profile's party is kept for the record but limits nothing.
"""

DEFAULT_SIZE = 20

# field: (provider, exclusive group or None, role within the group or None)
# A group's members each provide one role; roles default to the field, so two fields of a group need two members.
RAID_BUFFS = {
    'arcaneIntellect': ('Mage', None, None),
    'prayerOfSpirit': ('Priest', 'priest_spec', 'discipline'),
    'markOfTheWild': ('Druid', None, None),
    'powerWordFortitude': ('Priest', None, None),
    'shadowProtection': ('Priest', None, None),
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
# Highest values of numbered buffs a raid can provide yet, with the reason. The raid's Battle Shout is 1 for the
# trainer's rank 6, 2 for rank 7 and 3 for rank 7 with Battlegear of Wrath; rank 7 is taught by Manual of Battle
# Shout VII from the Ruins of Ahn'Qiraj, which has no announced date. The totems and Greater Blessings count ranks
# the same way: 1 is the trainer's top rank and 2 the rank a Ruins of Ahn'Qiraj book teaches.
_AQ20 = "from the Ruins of Ahn'Qiraj, which has no announced date"
CAPS = {('raidBuffs', 'battleShout'): (1, f"Battle Shout above 1 needs rank 7, taught by Manual of Battle Shout VII {_AQ20}"),
        ('raidBuffs', 'strengthOfEarthTotem'): (1, f"Strength of Earth Totem 2 is rank 5, taught by Tablet of Strength of Earth Totem V {_AQ20}"),
        ('raidBuffs', 'graceOfAirTotem'): (1, f"Grace of Air Totem 2 is rank 3, taught by Tablet of Grace of Air Totem III {_AQ20}"),
        ('individualBuffs', 'greaterBlessingOfMight'): (1, f"Greater Blessing of Might 2 is rank 2, which comes with Libram: Blessing of Might VII {_AQ20}"),
        ('individualBuffs', 'greaterBlessingOfWisdom'): (1, f"Greater Blessing of Wisdom 2 is rank 2, which comes with Libram: Blessing of Wisdom VI {_AQ20}"),
        # A damage shield's hits are the wearer's threat, but their size is another player's spell power, which a build
        # does not choose; upstream's own tank preset gives both 450.
        ('individualBuffs', 'thornsSpellPower'): (450, "Thorns' spell power is its druid's, held at 450 as upstream's tank preset has it"),
        ('partyBuffs', 'retributionAuraSpellPower'): (450, "Retribution Aura's spell power is its paladin's, held at 450 as upstream's tank preset has it")}
# Power Infusion raises magic damage by 20% for 15 seconds, and a raid's priests give it to its spellcasters: at most one
# for a damage-dealing caster spec, none for anyone else.
CASTER_SPECS = {'mage', 'warlock', 'dpsPriest', 'balanceDruid', 'elementalShaman'}
POWER_INFUSION = "a raid's priests give one Power Infusion to a spellcaster and none to other specs"
# Mana Tide Totem reaches only its shaman's party, and a party has room for one shaman's.
MANA_TIDE = 'one Mana Tide Totem reaches a party'
# A raid's druids give Innervate to its healers and casters; a player gets one at most.
INNERVATE = 'a raid\'s druids give a player one Innervate at most'


def caps(spec=None):
    """The highest value of each numbered buff for a player of the spec (a request's spec key, such as 'mage')."""
    return {**CAPS,
            ('individualBuffs', 'innervates'): (1, INNERVATE),
            ('partyBuffs', 'manaTideTotems'): (1, MANA_TIDE),
            ('individualBuffs', 'powerInfusions'): (1 if spec in CASTER_SPECS else 0, POWER_INFUSION)}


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


def _check(buffs, size, party, spec=None):
    """Return (problems, overflow): the chosen effects no one can provide, and how many there are."""
    problems = [f'{field} needs a legendary item nobody can have yet'
                for section, field, _ in chosen(buffs) if SECTIONS[section][field][0] == 'unavailable']
    problems += [reason for (section, field), (cap, reason) in caps(spec).items()
                 if not isinstance((buffs.get(section) or {}).get(field), str) and (buffs.get(section) or {}).get(field, 0) > cap]
    return problems, len(problems)


def validate(buffs, size, party, player_class=None, spec=None):
    """Return the reasons the raid cannot provide the chosen buffs."""
    return _check(buffs, size, party, spec)[0]


def fit(buffs, size, party, player_class=None, spec=None):
    """Drop chosen buffs, last listed first, until the raid can provide the rest. Returns (buffs, dropped)."""
    import copy
    buffs = copy.deepcopy(buffs);dropped = []
    for (section, field), (cap, _) in caps(spec).items():
        value = (buffs.get(section) or {}).get(field)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > cap:
            buffs[section][field] = cap;dropped.append(f'{field} {value} -> {cap}')
    while True:
        problems, overflow = _check(buffs, size, party, spec)
        if not problems:return buffs, dropped
        for section, field, _ in reversed(list(chosen(buffs))):
            trial = copy.deepcopy(buffs);trial[section].pop(field)
            if _check(trial, size, party, spec)[1] < overflow:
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


def describe(size, party, spec=None):
    return (f'A {size_of(size)}-player raid. Any raid buffs, party buffs, individual buffs and debuffs WoWSims offers may be '
            'chosen in any combination; the simulator decides which of them stack. Only effects that need a legendary nobody '
            'can have yet are refused, and battleShout is at most 1 (the trainer\'s rank 6; ranks above it need a book from '
            'the Ruins of Ahn\'Qiraj, which is not open). '
            + ('powerInfusions is at most 1, as a raid\'s priests give one to a spellcaster, ' if spec in CASTER_SPECS else
               'powerInfusions is 0, as a raid\'s priests give theirs to spellcasters, ')
            + 'manaTideTotems and innervates at most 1 each. '
            + '`./sim buffs` lists them.')
