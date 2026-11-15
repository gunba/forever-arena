#!/usr/bin/env python3
"""Write a gear restriction: items a profile's builds may not use on top of the arena's gear policy.

    tools/gear-restrictions.py no_epic_crafts_pvp_exalted [--forevergear DIR]

no_epic_crafts_pvp_exalted refuses
- epic crafted items: epic quality with a crafting source in upstream's database, whoever crafts them;
- the battleground factions' Exalted rewards: Arathi Basin's and the Darkspear Islands', whose items state the standing
  (read from ForeverGear's item data), and Alterac Valley's and Warsong Gulch's, whose quartermasters ask for it and
  whose items do not, listed here by name from the classic reward lists.

The restriction goes to profiles/restrictions/NAME.json; a profile names it in gear_restrictions."""
import argparse, json, re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'upstream/assets/database/db.json'
OUT = ROOT / 'profiles/restrictions'
FOREVERGEAR = Path.home() / 'Desktop/Projects/wow-addons/projects/ForeverGear'

# Battleground factions: Arathi Basin, Alterac Valley, Warsong Gulch, the Darkspear Islands.
PVP_FACTIONS = {509: 'The League of Arathor', 510: 'The Defilers', 729: 'Frostwolf Clan', 730: 'Stormpike Guard',
                889: 'Warsong Outriders', 890: 'Silverwing Sentinels', 2798: 'Darkspear Raiders',
                2799: 'Theramore Expeditionary Force'}
# Exalted at the quartermaster (warcraft.wiki.gg "Alterac Valley rewards"; Wowhead's Warsong Outriders guide). Every
# level's version of an item has the same name.
VENDOR_EXALTED = {
    'Alterac Valley': ['The Unstoppable Force', 'The Immovable Object', "Don Julio's Band", "Don Rodrigo's Band",
                       'The Lobotomizer', 'Tome of Fiery Arcana', 'Tome of the Ice Lord', 'Tome of Shadow Force',
                       "Therazane's Touch", 'Lei of the Lifegiver'],
    'Warsong Gulch': ['Berserker Bracers', "Dryad's Wrist Bindings", "Forest Stalker's Bracers", "Windtalker's Wristguards",
                      "Outrider's Silk Leggings", "Outrider's Leather Pants", "Outrider's Lizardhide Pants",
                      "Outrider's Chain Leggings", "Outrider's Mail Leggings", "Outrider's Plate Legguards",
                      "Sentinel's Silk Leggings", "Sentinel's Leather Pants", "Sentinel's Lizardhide Pants",
                      "Sentinel's Chain Leggings", "Sentinel's Lamellar Legguards", "Sentinel's Plate Legguards"],
}
ITEM = re.compile(r'^\[(\d+)\]=\{(.*)\},?$', re.M)
REP = re.compile(r'rep=\{f=(\d+),n="[^"]*",s="(\w+)"\}')


def no_epic_crafts_pvp_exalted(forevergear):
    items = json.loads(DB.read_text())['items']
    deny = {}
    for item in items:
        if item.get('quality') == 4 and any('crafted' in s for s in item.get('sources', [])):
            deny[item['id']] = f'{item["name"]}: epic crafted item'
    by_name = {}
    for item in items:
        by_name.setdefault(item['name'], []).append(item['id'])
    for place, names in VENDOR_EXALTED.items():
        for name in names:
            if name not in by_name:
                raise SystemExit(f'{name} is not in upstream\'s database')
            for item_id in by_name[name]:
                deny[item_id] = f'{name}: {place} reward at Exalted'
    for path in sorted(forevergear.glob('addon/ForeverGear_*/Items.lua')):
        for match in ITEM.finditer(path.read_text()):
            rep = REP.search(match[2])
            if rep and rep[2] == 'Exalted' and int(rep[1]) in PVP_FACTIONS:
                name = re.search(r'n="([^"]+)"', match[2])[1]
                deny[int(match[1])] = f'{name}: {PVP_FACTIONS[int(rep[1])]} reward at Exalted'
    return {'description': 'No epic crafted items and no battleground factions\' Exalted rewards',
            'deny': {str(k): deny[k] for k in sorted(deny)}}


RESTRICTIONS = {'no_epic_crafts_pvp_exalted': no_epic_crafts_pvp_exalted}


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
