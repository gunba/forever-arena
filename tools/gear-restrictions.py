#!/usr/bin/env python3
"""Write a gear restriction: items a profile's builds may not use on top of the arena's gear policy.

    tools/gear-restrictions.py NAME [--forevergear DIR]

no_epic_crafts_pvp_exalted refuses
- epic crafted items: epic quality with a crafting source in upstream's database, whoever crafts them, except those
  every recipe of which is new in Forever and takes no Arcanite Bar (Timbermaw Tunic), whose reagents are read from
  Wowhead's Forever recipe tooltips;
- crafts of any quality whose every recipe takes Arcanite Bar (Arcanite Champion, Heartseeker);
- epic honor gear (not reputation rewards), which in Forever needs rank 14;
- the battleground factions' Exalted rewards: Arathi Basin's and the Darkspear Islands', whose items state the standing
  (read from ForeverGear's item data), and Alterac Valley's and Warsong Gulch's, whose quartermasters ask for it and
  whose items do not, listed here by name from the classic reward lists.

no_epic_crafts_exalted_darkmoon_world_epics refuses those, every faction's Exalted rewards, the Darkmoon Cards, epics
that bind when equipped and drop only in the open world (Teebu's Blazing Longsword; a dungeon's epics stay, as do those
in WORLD_EPICS_ALLOWED), the Argent Dawn's Armaments of Battle rewards, the rewards of REPORTED_CLOSED_FACTIONS, every
battleground faction's reputation rewards, and the items listed in UNKNOWN_SOURCE, REPORTED_UNOBTAINABLE, WORLD_BOSS_LOOT and REFUSED.

no_ironfoe_persuader refuses Ironfoe and Persuader, two maces the restricted Fury builds leave out.

no_adaptive refuses Adaptive Combat Assistant for damage dealers; tanks may wear it.

no_blacksmithing refuses every item only blacksmiths make, for builds that leave out costly crafts such as
Enriched Thorium Helm.

no_pvp refuses every item whose only sources are honor vendors, battleground factions' reputation and battleground
quartermasters, at any rank or standing.

no_arcanite_crafts refuses the crafts whose every recipe takes Arcanite Bar, for builds that otherwise allow crafts.

no_warsong refuses Warsong Gulch's reputation rewards at any standing, for a player who has not started the reputation.

premier_blue lists Forever's blue Premier honor pieces, which cost honor but need no rank; a profile that refuses honor
gear (no_pvp) names it in allow_restrictions to admit them.

pvp_rank_9 refuses honor gear that needs a PvP rank above 9 (Champion's and Lieutenant Commander's helms and
shoulders, every epic), for builds whose player has reached rank 9.

no_enriched_thorium refuses the Enriched Thorium Helm, Breastplate and Leggings, for Blacksmithing builds that leave out
their Legionite and Azerothium Bars.

darkmoon lists the Darkmoon Faire's rewards alone, which unobtainable also refuses; a profile names it in
allow_restrictions to admit them.

unobtainable refuses only what cannot be had or does not work as simulated: the Darkmoon Faire's rewards (its cards,
ticket rewards and vendor gear), the items in UNKNOWN_SOURCE,
REPORTED_UNOBTAINABLE, WORLD_BOSS_LOOT and REFUSED, set pieces of no known source, and the rewards of REPORTED_CLOSED_FACTIONS, the Armaments of
Battle quests and the Armaments of War quests (an Abyssal High Lord's kill), the consumables in REFUSED_CONSUMABLES, the enchants in REFUSED_ENCHANTS and REPORTED_UNOBTAINABLE_ENCHANTS, and enchants whose formula drops only in a raid that is not open. The other restrictions include it; builds that allow epic crafts and PvP rewards take it alone.

The restriction goes to profiles/restrictions/NAME.json; a profile names it, or a list of them, in gear_restrictions."""
import argparse, concurrent.futures, importlib.util, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'build/db.json'
OUT = ROOT / 'profiles/restrictions'
FOREVERGEAR = Path.home() / 'Desktop/Projects/wow-addons/projects/ForeverGear'

# Battleground factions: Arathi Basin, Alterac Valley, Warsong Gulch, the Darkspear Islands.
PVP_FACTIONS = {509: 'The League of Arathor', 510: 'The Defilers', 729: 'Frostwolf Clan', 730: 'Stormpike Guard',
                889: 'Warsong Outriders', 890: 'Silverwing Sentinels', 2798: 'Darkspear Raiders',
                2799: 'Theramore Expeditionary Force'}
# Exalted at the quartermaster, and the Insignia Rank 6 quest rewards (warcraft.wiki.gg "Alterac Valley rewards";
# Wowhead's Warsong Outriders guide). Every level's version of an item has the same name.
VENDOR_EXALTED = {
    'Alterac Valley': ['The Unstoppable Force', 'The Immovable Object', "Don Julio's Band", "Don Rodrigo's Band",
                       'The Lobotomizer', 'Tome of Fiery Arcana', 'Tome of the Ice Lord', 'Tome of Shadow Force',
                       "Therazane's Touch", 'Lei of the Lifegiver', 'Stormpike Insignia Rank 6', 'Frostwolf Insignia Rank 6'],
    'Warsong Gulch': ['Berserker Bracers', "Dryad's Wrist Bindings", "Forest Stalker's Bracers", "Windtalker's Wristguards",
                      "Outrider's Silk Leggings", "Outrider's Leather Pants", "Outrider's Lizardhide Pants",
                      "Outrider's Chain Leggings", "Outrider's Mail Leggings", "Outrider's Plate Legguards",
                      "Sentinel's Silk Leggings", "Sentinel's Leather Pants", "Sentinel's Lizardhide Pants",
                      "Sentinel's Chain Leggings", "Sentinel's Lamellar Legguards", "Sentinel's Plate Legguards"],
}
ITEM = re.compile(r'^\[(\d+)\]=\{(.*)\},?$', re.M)
REP = re.compile(r'rep=\{f=(\d+),n="([^"]*)",s="(\w+)"\}')
# Items with no source on Wowhead, upstream, ForeverGear or Forever's item databases, which the game client hides
# until one first drops.
UNKNOWN_SOURCE = {284716: 'Band of the Better Half', 284086: "Scarlet Executioner's Guise", 284102: 'Signet of the Soulless Rider',
                  280082: 'Staff of Sorrow'}
# Items players report they cannot get, whatever the databases say.
REPORTED_UNOBTAINABLE = {12895: 'Breastplate of the Chromatic Flight', 22678: 'Talisman of Ascendance',
                         274237: "Premier Centurion's Scaled Boots", 284261: 'Magically Fortified Legguards',
                         18168: 'Force Reactive Disk', 22385: 'Titanic Leggings',
                         # The secret Darkened Glaive quest (Sonya Darkhallow's drop, then Umbrinoth); on 21 Dec 2026 no
                         # player was known to have finished it.
                         276786: "Quel'Shalla, the Perfect Darkness"}
# Factions players report no reputation can be earned with, so none of their rewards can be had.
REPORTED_CLOSED_FACTIONS = {2819: 'The Watchers'}
# World boss loot: the epics in Wowhead Classic's drop tables of Azuregos, Lord Kazzak and the four Emerald Dragons that
# upstream's database has, and the rewards of The Nightmare Manifests, the quest a Nightmare Engulfed Object starts.
WORLD_BOSS_LOOT = {17111: 'Blazefury Medallion', 18543: 'Ring of Entropy', 18665: 'The Eye of Shadow',
                   20580: 'Hammer of Bestial Fury', 20622: 'Dragonheart Necklace', 20624: 'Ring of the Unliving',
                   20632: 'Mindtear Band', 20636: 'Hibernation Crystal', 20639: 'Strangely Glyphed Legplates',
                   21531: 'Drake Tooth Necklace', 21532: 'Drudge Boots',
                   # Silithus's summoned Abyssal Council lords, outdoor bosses that come with Ahn'Qiraj.
                   20682: 'Elemental Focus Band', 20685: 'Wavefront Necklace'}
# Raid loot of classic item ids that upstream's database holds with no source, which Wowhead's Forever database shows
# dropping in the raids that opened on 9 December 2026.
RAID_DROPS = {18202: "Eskhandar's Left Claw (Bandalar, Summit Guardian)", 18204: "Eskhandar's Pelt (Chillhowl)"}
# Open-world epics that bind when equipped which the restricted builds may still wear.
WORLD_EPICS_ALLOWED = {14552: 'Stockade Pauldrons', 871: 'Flurry Axe'}
# Items whose simulated value a damage dealer does not get in game.
REFUSED = {# docs/simulator-issues.md: the simulator overstates it.
           280071: "Flamebreak Talisman: upstream gives its elemental-only Agility against any target"}
# Enchants that Wowhead's Forever database knows only as a PTR scroll (or a Season of Discovery discovery it says may
# not be in Forever), with no formula that teaches them.
REFUSED_ENCHANTS = {7603: 'Enchant Shield - Law of Nature', 7645: 'Enchant Chest - Living Stats',
                    7941: 'Enchant 2H Weapon - Grand Arcanist'}
# Consumables refused for the same reasons, or because the event that gives them is not in the game.
# The Darkmoon Faire's vendors of gear.
DARKMOON_VENDORS = {'Lhara'}
# Enchants players report they cannot get yet.
REPORTED_UNOBTAINABLE_ENCHANTS = {}
REFUSED_CONSUMABLES = {284868: 'Holy Hand Grenade of Alterac: the simulator leaves out its backfire',
                       1400: 'Swiftfeather Token: no known source; the game files mark it unused',
                       4945: 'Faintly Glowing Skull: single-use, which the simulator does not limit',
                       15723: 'Tea with Sugar: a one-time quest reward with three charges, which a raider cannot replace',
                       **{i: f'{n}: a Scourge Invasion reward; the invasion comes with Naxxramas, which has no announced date'
                          for i, n in ((23194, 'Lesser Mark of the Dawn'), (23195, 'Mark of the Dawn'), (23196, 'Greater Mark of the Dawn'))}}
ARCANITE_BAR = 12360
BLACKSMITHING = 2  # upstream's profession id
# Forever's new recipes have spell ids above every classic one.
FIRST_NEW_RECIPE = 1_000_000
# ForeverGear source kinds that are the open world: a mob's or a zone's drop outside an instance, or "world drop".
WORLD = {'W', 'D', 'Z'}
# PvP ranks by their Alliance and Horde titles.
TITLE_RANKS = {'Knight-Captain': 8, 'Legionnaire': 8, 'Knight-Champion': 9, 'Centurion': 9, 'Lieutenant Commander': 10,
               'Champion': 10, 'Commander': 11, 'Lieutenant General': 11, 'Marshal': 12, 'General': 12,
               'Field Marshal': 13, 'Warlord': 13, 'Grand Marshal': 14, 'High Warlord': 14}


def battleground_rewards(items):
    """{id: faction or vendor} of the items whose every source is PvP: honor gear, a battleground faction's reputation
    reward, or an item sold by a battleground quartermaster (any vendor that sells a battleground faction's reputation
    reward or a VENDOR_EXALTED item). Alterac Valley's and Warsong Gulch's quartermaster items carry no reputation
    source in upstream's database, whatever standing they ask for."""
    exalted = {name for rewards in VENDOR_EXALTED.values() for name in rewards}
    def faction(source):
        return 'rep' in source and source['rep'].get('repFactionId') in PVP_FACTIONS
    quartermasters = {s['soldBy']['npcId']: s['soldBy'].get('npcName') for item in items
                      if item['name'] in exalted or any(faction(s) for s in item.get('sources') or [])
                      for s in item.get('sources') or [] if 'soldBy' in s}
    out = {}
    for item in items:
        sources = item.get('sources') or []
        # Honor gear may also be listed under its vendor (Lady Palanseer's Blood Guard's gear).
        honor = any('pvp' in s for s in sources) and all('pvp' in s or 'soldBy' in s for s in sources)
        if not sources or not (honor or all('pvp' in s or faction(s) or ('soldBy' in s and s['soldBy']['npcId'] in quartermasters) for s in sources)):
            continue
        rep = next((PVP_FACTIONS[s['rep']['repFactionId']] for s in sources if faction(s)), None)
        vendor = next((quartermasters[s['soldBy']['npcId']] for s in sources if 'soldBy' in s and s['soldBy']['npcId'] in quartermasters), None)
        out[item['id']] = rep or ('honor gear' if any('pvp' in s for s in sources) else f'sold by {vendor}, a battleground quartermaster')
    return out


def forevergear_items(forevergear):
    """{item id: (record text, [source records])} from ForeverGear's per-class item data."""
    out = {}
    for path in sorted(forevergear.glob('addon/ForeverGear_*/Items.lua')):
        text = path.read_text()
        table = text[text.index('local S = {'):text.index('local I = {')].splitlines()[1:]
        for match in ITEM.finditer(text):
            sources = re.search(r'src=\{([\d,]+)\}', match[2])
            out[int(match[1])] = (match[2], [table[int(i) - 1] for i in sources[1].split(',')] if sources else [])
    return out


def item_names():
    return {item['id']: item['name'] for item in json.loads(DB.read_text())['items']}


def recipe_reagents(spells):
    """{recipe spell: the item ids it takes}, from Wowhead's Forever recipe tooltips, read once per run."""
    missing = sorted(set(spells) - set(REAGENTS))
    if missing:
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            REAGENTS.update(zip(missing, pool.map(crafter_policy().reagents, missing)))
    unread = [spell for spell in spells if REAGENTS[spell] is None]
    if unread:
        raise SystemExit(f'could not read {len(unread)} recipe tooltips, such as {unread[:5]}; nothing written')
    return {spell: REAGENTS[spell] for spell in spells}


REAGENTS = {}


def crafter_policy():
    """tools/crafter-policy.py as a module: its recipe reader and its CLOSED raid materials."""
    if 'module' not in CRAFTER_POLICY:
        spec = importlib.util.spec_from_file_location('crafter_policy', ROOT / 'tools/crafter-policy.py')
        CRAFTER_POLICY['module'] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(CRAFTER_POLICY['module'])
    return CRAFTER_POLICY['module']


CRAFTER_POLICY = {}


def recipes(item):
    return [s['crafted'].get('spellId') for s in item.get('sources', []) if 'crafted' in s]


def new_crafts_without_arcanite(items):
    """The ids of epic crafted items every recipe of which is new in Forever and takes no Arcanite Bar."""
    chosen = {item['id']: recipes(item) for item in items
              if item.get('quality') == 4 and recipes(item) and all(spell and spell >= FIRST_NEW_RECIPE for spell in recipes(item))}
    taken = recipe_reagents({spell for ids in chosen.values() for spell in ids})
    return {item for item, ids in chosen.items() if not any(ARCANITE_BAR in taken[spell] for spell in ids)}


def arcanite_crafts(items):
    """{id: name} of the items whose only sources are recipes, each of which takes Arcanite Bar (Arcanite Champion,
    Heartseeker). Arcanite Bar needs a transmute on a day's cooldown, so these are refused whatever their quality.
    Items below level 50 are not read: Arcanite Bar is a skill 275 material."""
    chosen = {item['id']: recipes(item) for item in items
              if item.get('sources') and all('crafted' in s for s in item['sources']) and all(recipes(item))
              and max(item.get('reqLvl') or 0, *(o.get('ilvl', 0) for o in (item.get('scalingOptions') or {}).values())) >= 50}
    taken = recipe_reagents({spell for ids in chosen.values() for spell in ids})
    names = {item['id']: item['name'] for item in items}
    return {item: names[item] for item, ids in chosen.items() if all(ARCANITE_BAR in taken[spell] for spell in ids)}


def refused_enchants():
    """Enchant ids to the reasons they are refused: REFUSED_ENCHANTS, REPORTED_UNOBTAINABLE_ENCHANTS, every enchant
    whose formula drops only in raids the gear policy excludes (Enchant Weapon - Spell Power, Molten Core), and every
    crafted one each recipe of which needs a material only a closed raid gives (Core Armor Kit, Core Leather)."""
    raids = set(json.loads((ROOT / 'profiles/gear-policy.json').read_text()).get('excluded_zones', []))
    db = json.loads(DB.read_text())
    zones = {zone['id']: zone['name'] for zone in db.get('zones', [])}
    out = {k: f'{v}: only a PTR scroll, no formula, in Forever' for k, v in REFUSED_ENCHANTS.items()}
    out.update(REPORTED_UNOBTAINABLE_ENCHANTS)
    for enchant in db['enchants']:
        drops = [s['drop'].get('zoneId') for s in enchant.get('sources') or [] if 'drop' in s]
        if drops and len(drops) == len(enchant['sources']) and all(zone in raids for zone in drops):
            where = ', '.join(sorted({zones.get(zone, str(zone)) for zone in drops}))
            out.setdefault(enchant['effectId'], f'{enchant["name"]}: its formula drops only in {where}, which is not open')
    crafted = {enchant['effectId']: (enchant['name'], recipes(enchant)) for enchant in db['enchants']
               if enchant.get('sources') and all('crafted' in s for s in enchant['sources']) and all(recipes(enchant))}
    taken = recipe_reagents({spell for _, ids in crafted.values() for spell in ids})
    closed = crafter_policy().CLOSED
    for effect, (name, ids) in crafted.items():
        needs = [sorted(closed[m] for m in taken[spell] if m in closed) for spell in ids]
        if all(needs):
            out.setdefault(effect, f'{name}: its recipe needs {", ".join(needs[0])}')
    return out


def pvp_exalted_rewards(forevergear, items):
    """{id: reason} of the battleground factions' Exalted rewards: VENDOR_EXALTED, and the items ForeverGear or
    upstream's database list as a PVP_FACTIONS reward at Exalted."""
    names = item_names()
    deny = {}
    by_name = {}
    for item in items:
        by_name.setdefault(item['name'], []).append(item['id'])
    for place, rewards in VENDOR_EXALTED.items():
        for name in rewards:
            if name not in by_name:
                raise SystemExit(f'{name} is not in upstream\'s database')
            for item_id in by_name[name]:
                deny[item_id] = f'{name}: {place} reward at Exalted'
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rep = REP.search(record)
        if rep and rep[3] == 'Exalted' and int(rep[1]) in PVP_FACTIONS:
            deny[item_id] = f'{names.get(item_id, item_id)}: {PVP_FACTIONS[int(rep[1])]} reward at Exalted'
    for item in items:
        for s in item.get('sources') or []:
            if 'rep' in s and s['rep'].get('repLevel') == 8 and s['rep'].get('repFactionId') in PVP_FACTIONS:
                deny.setdefault(item['id'], f'{item["name"]}: {PVP_FACTIONS[s["rep"]["repFactionId"]]} reward at Exalted')
    return deny


def no_pvp_exalted(forevergear):
    """The battleground factions' Exalted rewards alone (Alterac Valley, Warsong Gulch, Arathi Basin and the Darkspear
    Islands)."""
    deny = pvp_exalted_rewards(forevergear, json.loads(DB.read_text())['items'])
    return {'description': 'No battleground factions\' Exalted rewards', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def no_epic_crafts_pvp_exalted(forevergear):
    items = json.loads(DB.read_text())['items']
    names = item_names()
    allowed = new_crafts_without_arcanite(items)
    deny = {}
    for item in items:
        if item.get('quality') == 4 and any('crafted' in s for s in item.get('sources', [])) and item['id'] not in allowed:
            deny[item['id']] = f'{item["name"]}: epic crafted item'
    for item_id, name in arcanite_crafts(items).items():
        deny.setdefault(item_id, f'{name}: its recipe takes Arcanite Bar')
    deny.update(pvp_exalted_rewards(forevergear, items))
    reputation_rewards = {item_id for item_id, (record, _) in forevergear_items(forevergear).items() if REP.search(record)}
    # Forever's epic honor gear needs rank 14, whatever rank the item itself names; reputation rewards stay.
    for item in items:
        sources = item.get('sources', [])
        if item['id'] not in deny and item.get('quality') == 4 and any('pvp' in s for s in sources) and not any('rep' in s for s in sources) \
                and item['id'] not in reputation_rewards:
            deny.setdefault(item['id'], f'{item["name"]}: epic honor gear, which needs rank 14')
    return {'description': 'No epic crafted items (but Forever\'s new recipes without Arcanite Bar), no crafts whose '
                           'recipes take Arcanite Bar, no epic honor gear and no battleground factions\' Exalted rewards',
            'deny': {str(k): deny[k] for k in sorted(deny)}}


def premier_blue(_):
    """Forever's blue Premier honor pieces: honor gear that needs no PvP rank (its epics, named for a rank's title, do)."""
    deny = {item['id']: f'{item["name"]}: blue Premier honor gear, no rank needed' for item in json.loads(DB.read_text())['items']
            if item['name'].startswith('Premier ') and item.get('quality') == 3 and any('pvp' in s for s in item.get('sources') or [])}
    return {'description': "Forever's blue Premier honor pieces (no rank needed), for allow_restrictions",
            'deny': {str(k): deny[k] for k in sorted(deny)}}


# Warsong Gulch's reputation factions.
WARSONG = {889: 'Warsong Outriders', 890: 'Silverwing Sentinels'}


def no_warsong(forevergear):
    """Warsong Gulch's reputation rewards, for a player who has not started the reputation: items with a Warsong
    Outriders or Silverwing Sentinels reputation source in upstream's database or ForeverGear's item data, and the
    Warsong Gulch quartermasters' wares, which upstream lists without one; an item with a source outside PvP stays."""
    items = json.loads(DB.read_text())['items']
    names = item_names()
    exalted = set(VENDOR_EXALTED['Warsong Gulch'])
    def faction(source):
        return 'rep' in source and source['rep'].get('repFactionId') in WARSONG
    quartermasters = {s['soldBy']['npcId'] for item in items if item['name'] in exalted or any(faction(s) for s in item.get('sources') or [])
                      for s in item.get('sources') or [] if 'soldBy' in s}
    def warsong(source):
        return faction(source) or ('soldBy' in source and source['soldBy']['npcId'] in quartermasters)
    deny = {}
    for item in items:
        sources = item.get('sources') or []
        if any(warsong(s) for s in sources) and all(warsong(s) or 'pvp' in s for s in sources):
            deny[item['id']] = f'{item["name"]}: Warsong Gulch reputation reward'
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rep = REP.search(record)
        if rep and int(rep[1]) in WARSONG:
            deny.setdefault(item_id, f'{names.get(item_id, item_id)}: {WARSONG[int(rep[1])]} reward')
    return {'description': 'No Warsong Gulch reputation rewards (Warsong Outriders, Silverwing Sentinels)',
            'deny': {str(k): deny[k] for k in sorted(deny)}}


def darkmoon_rewards():
    """The Darkmoon Faire's rewards: its cards, its ticket quests' rewards and Lhara's wares (Amulet of the Darkmoon,
    Darkmoon Ring)."""
    deny = {}
    for item in json.loads(DB.read_text())['items']:
        if item['name'].startswith('Darkmoon Card:'):
            deny[item['id']] = f'{item["name"]}: Darkmoon Card, reported not obtainable'
        sources = item.get('sources') or []
        if sources and all(re.search(r'\bTickets - ', s['quest'].get('name', '')) if 'quest' in s else
                           s['soldBy'].get('npcName') in DARKMOON_VENDORS if 'soldBy' in s else False for s in sources):
            deny.setdefault(item['id'], f'{item["name"]}: Darkmoon Faire reward, reported not obtainable')
    return deny


def darkmoon(_):
    """The Darkmoon Faire's rewards alone, which unobtainable also refuses. A profile lists darkmoon in
    allow_restrictions to admit them past unobtainable."""
    deny = darkmoon_rewards()
    return {'description': 'Darkmoon Faire rewards', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def watchers(forevergear):
    """The Watchers' rewards alone, which unobtainable also refuses. A profile lists watchers in allow_restrictions
    to admit them past unobtainable: Jordan's raid builds wear the ring at Exalted (10 Dec 2026)."""
    deny = {k: v for k, v in unobtainable(forevergear)['deny'].items() if 'The Watchers reward' in v}
    return {'description': "The Watchers' rewards", 'deny': deny}


def unobtainable(forevergear):
    """Items the gear policy admits that cannot be had or do not work as simulated, whatever else a build allows."""
    names = item_names()
    deny = {}
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rep = REP.search(record)
        if rep and int(rep[1]) in REPORTED_CLOSED_FACTIONS:
            deny[item_id] = f'{names.get(item_id, item_id)}: {rep[2]} reward; players report the reputation cannot be earned'
    deny.update(darkmoon_rewards())
    for item_id, name in UNKNOWN_SOURCE.items():
        deny[item_id] = f'{name}: no known source'
    for item_id, name in REPORTED_UNOBTAINABLE.items():
        deny[item_id] = f'{name}: reported not obtainable'
    for item_id, name in WORLD_BOSS_LOOT.items():
        deny[item_id] = f'{name}: world boss loot'
    # Players report Talisman of Ascendance not obtainable; the Argent Dawn's Armaments of Battle quests that give it
    # pay out for Valor Tokens, so their other rewards go with it.
    for item in json.loads(DB.read_text())['items']:
        quests = [s['quest'].get('name', '') for s in item.get('sources') or [] if 'quest' in s]
        if quests and all('Armaments of Battle' in q for q in quests):
            deny.setdefault(item['id'], f'{item["name"]}: Argent Dawn Armaments of Battle reward, reported not obtainable')
        # The Cenarion Circle's Armaments of War pay for killing an Abyssal High Lord, an outdoor raid boss; each
        # class has its own quest.
        if quests and all(q == 'Armaments of War' for q in quests):
            deny.setdefault(item['id'], f'{item["name"]}: Armaments of War reward, for killing an Abyssal High Lord (world boss)')
    # Each Dungeon Set 2 comes twice in the item data, the second copy (Sorcerer's Gloves beside Sorcerer's Gauntlets)
    # with no vendor, quest or drop in upstream's database or on Wowhead; so do a few other set pieces. Forever's own
    # items (ids from the gear policy's new_item_id_floor) are left to the policy: the raids' tier pieces come with no
    # source in upstream's database while their crafted namesakes (Battlegear of Glory) have one.
    floor = json.loads((ROOT / 'profiles/gear-policy.json').read_text())['new_item_id_floor']
    fg = forevergear_items(forevergear)
    sets = {}
    for item in json.loads(DB.read_text())['items']:
        if item.get('setName'):
            sets.setdefault(item['setName'], []).append(item)
    for pieces in sets.values():
        if any(item.get('sources') for item in pieces):
            for item in pieces:
                if (not item.get('sources') and item['id'] < floor and item['id'] not in RAID_DROPS
                        and (item['id'] not in fg or 'na="nosource"' in fg[item['id']][0])):
                    deny.setdefault(item['id'], f'{item["name"]}: set piece of no known source')
    deny.update(REFUSED)
    return {'description': 'Darkmoon Cards, items of no known source, world boss loot, The Watchers\' and the Armaments of Battle rewards, '
                           'items players report they cannot get, and items and consumables whose simulated value the wearer does not get',
            'deny': {str(k): deny[k] for k in sorted(deny)},
            'deny_consumables': {str(k): v for k, v in sorted(REFUSED_CONSUMABLES.items())},
            'deny_enchants': {str(k): v for k, v in sorted(refused_enchants().items())}}


def no_epic_crafts_exalted_darkmoon_world_epics(forevergear):
    deny = {int(k): v for k, v in no_epic_crafts_pvp_exalted(forevergear)['deny'].items()}
    names = item_names()
    for item in json.loads(DB.read_text())['items']:
        if item['name'].startswith('Darkmoon Card:'):
            deny[item['id']] = f'{item["name"]}: Darkmoon Card'
    for item_id, (record, sources) in forevergear_items(forevergear).items():
        name = names.get(item_id, item_id)
        rep = REP.search(record)
        if rep and rep[3] == 'Exalted':
            deny[item_id] = f'{name}: {rep[2]} reward at Exalted'
        kinds = {re.search(r'k="(\w)"', s)[1] for s in sources if 'inst=1' not in s and re.search(r'k="(\w)"', s)}
        in_instance = any('inst=1' in s for s in sources)
        if re.search(r'\bq=4\b', record) and re.search(r'\bb=2\b', record) and not in_instance and kinds <= WORLD \
                and item_id not in deny and item_id not in WORLD_EPICS_ALLOWED:
            deny[item_id] = f'{name}: epic world drop that binds when equipped'
    # Battleground reputation rewards at any standing, as the tank asked; honor gear below rank 14 stays.
    for item in json.loads(DB.read_text())['items']:
        factions = [s['rep'].get('repFactionId') for s in item.get('sources') or [] if 'rep' in s]
        if any(f in PVP_FACTIONS for f in factions):
            deny.setdefault(item['id'], f'{item["name"]}: {PVP_FACTIONS[next(f for f in factions if f in PVP_FACTIONS)]} reward')
    for item_id, where in battleground_rewards(json.loads(DB.read_text())['items']).items():
        if where != 'honor gear':
            deny.setdefault(item_id, f'{names.get(item_id, item_id)}: battleground reputation reward, {where}')
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rep = REP.search(record)
        if rep and int(rep[1]) in PVP_FACTIONS:
            deny.setdefault(item_id, f'{names.get(item_id, item_id)}: {PVP_FACTIONS[int(rep[1])]} reward')
    deny.update({int(k): v for k, v in unobtainable(forevergear)['deny'].items()})
    return {'description': 'No epic crafted items (but Forever\'s new recipes without Arcanite Bar), crafts whose recipes '
                           'take Arcanite Bar, Exalted rewards, '
                           'Darkmoon Cards, world-drop epics that bind when equipped, or items of no known source',
            'deny': {str(k): deny[k] for k in sorted(deny)},
            'deny_consumables': {str(k): v for k, v in sorted(REFUSED_CONSUMABLES.items())},
            'deny_enchants': {str(k): v for k, v in sorted(refused_enchants().items())}}


def no_blacksmithing(_):
    """Every item whose only sources are Blacksmithing recipes (Enriched Thorium Helm, Warder's plate)."""
    deny = {}
    for item in json.loads(DB.read_text())['items']:
        sources = item.get('sources') or []
        if sources and all('crafted' in s and s['crafted'].get('profession') == BLACKSMITHING for s in sources):
            deny[item['id']] = f'{item["name"]}: made only by blacksmiths'
    return {'description': 'No items made only by blacksmiths', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def no_pvp(forevergear):
    """Every item whose only sources are PvP: honor vendors and the battleground factions' reputation rewards."""
    names = item_names()
    deny = {item_id: f'{names[item_id]}: PvP reward ({where})' for item_id, where in battleground_rewards(json.loads(DB.read_text())['items']).items()}
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rep = REP.search(record)
        if rep and int(rep[1]) in PVP_FACTIONS:
            deny.setdefault(item_id, f'{names.get(item_id, item_id)}: {PVP_FACTIONS[int(rep[1])]} reward')
    return {'description': 'No PvP rewards (honor gear and battleground reputation rewards)', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def pvp_rank_9(forevergear):
    """Items that need a PvP rank above 9: classic honor gear whose ForeverGear record asks for a higher rank (pr, the
    rank plus 4), and Forever's epic Premier gear named for a higher rank's title. A Premier epic is its blue piece
    upgraded with a seal of that rank (wrist and waist at rank 8, feet at 9, hands at 10, legs and shoulders at 12,
    chest and head at 13, weapons at 14; warcraftmaps.com "PvP Ranks and Honor in WoW Forever"); the blue Premier
    pieces need no rank."""
    names = item_names()
    deny = {}
    for item_id, (record, _) in forevergear_items(forevergear).items():
        rank = re.search(r'\bpr=(\d+)', record)
        if rank and int(rank[1]) - 4 > 9:
            deny[item_id] = f'{names.get(item_id, item_id)}: needs PvP rank {int(rank[1]) - 4}'
    for item in json.loads(DB.read_text())['items']:
        title = re.match(r"Premier (.+?)'s ", item['name'])
        rank = TITLE_RANKS.get(title[1]) if title else None
        if rank and rank > 9 and item.get('quality') == 4:
            deny.setdefault(item['id'], f'{item["name"]}: needs PvP rank {rank}')
    return {'description': 'No honor gear above PvP rank 9', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def no_arcanite_crafts(_):
    deny = {k: f'{v}: its recipe takes Arcanite Bar' for k, v in arcanite_crafts(json.loads(DB.read_text())['items']).items()}
    return {'description': 'No crafts whose recipes take Arcanite Bar', 'deny': {str(k): deny[k] for k in sorted(deny)}}


def no_adaptive(_):
    return {'description': 'No Adaptive Combat Assistant',
            'deny': {'272437': 'Adaptive Combat Assistant: left out of the damage dealers\' builds, its shield paying out only '
                               'when the wearer takes damage'}}


def no_ironfoe_persuader(_):
    return {'description': 'No Ironfoe or Persuader',
            'deny': {'11684': 'Ironfoe: left out of the restricted Fury builds', '22384': 'Persuader: left out of the restricted Fury builds'}}


def no_enriched_thorium(_):
    """The Enriched Thorium Helm, Breastplate and Leggings, whose recipes take Legionite and Azerothium Bars (the helm
    sells for 800 gold or more), for builds that allow Blacksmithing otherwise."""
    deny = {item['id']: f'{item["name"]}: Enriched Thorium craft, refused for its cost'
            for item in json.loads(DB.read_text())['items'] if item['name'].startswith('Enriched Thorium ')}
    return {'description': 'No Enriched Thorium crafts', 'deny': {str(k): deny[k] for k in sorted(deny)}}


# farm_consumables: what a solo farmer spends on a consumable per hour of farming, at most. Jordan, 24 Nov 2026, for
# the Scarlet Monastery Cathedral farm: "consumes that are so cheap they are free"; 0.25 gold is about 0.3% of that
# farm's 80 gold an hour.
FARM_GOLD_PER_HOUR = 0.25
FARM_SNAPSHOTS = Path.home() / '.cache/forever-gold/snapshots'
FARM_MARKET = Path.home() / 'Desktop/Projects/forever-gold/gold'
# Minutes a buff consumable lasts, by upstream's ConsumableType (flask, food, scroll, imbue, elixir), and the exceptions.
FARM_BUFF_MINUTES = {2: 120, 3: 15, 4: 30, 6: 30, 11: 60}
FARM_MINUTES = {12820: 20}  # Winterfall Firewater
FARM_PULLS_PER_HOUR = 20


def farm_consumables(_):
    """Every consumable whose hourly cost on the gold arena's latest Horde auction snapshot passes FARM_GOLD_PER_HOUR:
    a buff for each time it runs out, anything pressed (potions, explosives, devices) as often as its cooldown allows,
    at most once a pull when it states none. One with no auction price is refused too, its cost being unknown."""
    import sys
    sys.path.insert(0, str(FARM_MARKET))
    from market import Market
    snapshot = sorted(p for p in FARM_SNAPSHOTS.iterdir() if p.is_dir())[-1]
    market = Market(snapshot)
    deny = {}
    for c in json.loads(DB.read_text())['consumables']:
        price = market.ah_price(c['id'])
        if price is None:
            deny[c['id']] = f'{c["name"]}: no auction price on the {snapshot.name} snapshot'
            continue
        kind = c.get('type', 0)
        if kind in FARM_BUFF_MINUTES:
            uses = 60 / FARM_MINUTES.get(c['id'], FARM_BUFF_MINUTES[kind])
        else:
            cooldowns = [max(e.get('onUse', {}).get('categoryCooldownMs', 0) or 0, e.get('onUse', {}).get('cooldownMs', 0) or 0)
                         for e in c.get('itemEffects') or []]
            cooldown = max(cooldowns, default=0)
            uses = min(3_600_000 / cooldown, 60) if cooldown > 0 else FARM_PULLS_PER_HOUR
        gold = price * uses / 10_000
        if gold > FARM_GOLD_PER_HOUR:
            deny[c['id']] = f'{c["name"]}: {gold:.2f} gold an hour of farming on the {snapshot.name} snapshot'
    return {'description': f'Consumables over {FARM_GOLD_PER_HOUR} gold an hour of farming on the {snapshot.name} Horde auction snapshot',
            'deny': {}, 'deny_consumables': {str(k): deny[k] for k in sorted(deny)}}


RESTRICTIONS = {'farm_consumables': farm_consumables, 'no_enriched_thorium': no_enriched_thorium, 'darkmoon': darkmoon, 'no_pvp_exalted': no_pvp_exalted,
                'no_epic_crafts_pvp_exalted': no_epic_crafts_pvp_exalted,
                'no_epic_crafts_exalted_darkmoon_world_epics': no_epic_crafts_exalted_darkmoon_world_epics,
                'no_ironfoe_persuader': no_ironfoe_persuader, 'no_adaptive': no_adaptive, 'no_blacksmithing': no_blacksmithing,
                'no_pvp': no_pvp, 'no_arcanite_crafts': no_arcanite_crafts, 'pvp_rank_9': pvp_rank_9, 'unobtainable': unobtainable,
                'no_warsong': no_warsong, 'premier_blue': premier_blue, 'watchers': watchers}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('name', choices=sorted(RESTRICTIONS))
    parser.add_argument('--forevergear', type=Path, default=FOREVERGEAR)
    args = parser.parse_args()
    restriction = RESTRICTIONS[args.name](args.forevergear)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f'{args.name}.json').write_text(json.dumps(restriction, indent=1) + '\n')
    print(f'{args.name}: {len(restriction["deny"])} items')


if __name__ == '__main__':
    main()
