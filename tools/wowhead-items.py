#!/usr/bin/env python3
"""Turns Wowhead's records of new Forever items into items the arena's engine and tools know.

usage: tools/wowhead-items.py [--folder DIR] [--min-ilvl N]

Upstream's database holds the items of the game files it reads, and raid loot reaches Wowhead first, from players'
game caches. .pi/tools/wowhead_items.js collects Wowhead's records in Chrome into DIR (default
~/.cache/forever-arena/wowhead/): rows.json, the list rows that carry each item's stats, and tooltips.json, whose
text carries its effects, set and uniqueness. This writes every equippable item of item level N (default 60) or
more that upstream lacks to engine/items/wowhead.json, which the engine embeds (engine/extraitems.go) and
tools/build.sh merges into build/db.json for the Python tools.

Stats come from the rows, whose fields match upstream's stats on every item both hold, except for the lines rows
get wrong, which are read from the tooltip: bonuses against a creature type (rows leave them out), and bonuses an
area adds to or doubles (rows add the area's part to the base, or leave the line out). Any other effect line of the
tooltip that is not one of the row's stats (a proc, a use, a bonus at night or in water) is not modelled: the item still counts its stats, and the line is listed under "unmodelled" in the output and in this
script's report, so a build that wears the item is known to undervalue it. Wowhead lists no source for these items
yet; each gets a drop source named for that."""
import argparse, html, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / 'upstream/assets/database/db.json'
OUT = ROOT / 'engine/items/wowhead.json'
SOURCE = 'New in Forever: raid or dungeon loot seen on Wowhead, whose drop is not listed yet'

# Wowhead row field -> upstream stat ids (proto Stat), as the rows of items both databases hold show.
STATS = {'str': [0], 'agi': [1], 'sta': [2], 'int': [3], 'splheal': [4], 'spldmg': [5], 'splpwr': [4, 5],
         'arcsplpwr': [6], 'firsplpwr': [7], 'frosplpwr': [8], 'holsplpwr': [9], 'natsplpwr': [10], 'shasplpwr': [11],
         'splpen': [12], 'spi': [13], 'atkpwr': [14, 15], 'rgdatkpwr': [15], 'feratkpwr': [16], 'hitrtng': [17],
         'critstrkrtng': [18], 'hastertng': [19], 'armorpenrtng': [20], 'exprtng': [21], 'defrtng': [22],
         'blockrtng': [23], 'blockamount': [24], 'dodgertng': [25], 'parryrtng': [26], 'armor': [27],
         'armorbonus': [28], 'health': [29], 'mana': [30], 'manargn': [31], 'arcres': [32], 'firres': [33],
         'frores': [34], 'natres': [35], 'shares': [36]}
MOB_TYPES = {'beast': 1, 'demon': 2, 'dragonkin': 3, 'elemental': 4, 'giant': 5, 'humanoid': 6, 'mechanical': 7,
             'undead': 8}
AREAS = {'Forest and Grassland': 1, 'Mountainous': 2, 'Snowy': 3, 'Desert': 4, 'Swamp': 5, 'Wasteland': 6,
         'Haunted': 7, 'Cavernous': 8, 'Volcanic': 9}
# Percent lines as ratings: the rating of 1% in the rows of these items.
PERCENT = [(r'Improves your chance to get a critical strike by ([\d.]+)%\.', [18], 14),
           (r'Improves your chance to hit by ([\d.]+)%\.', [17], 10),
           (r'Increases your chance to Block attacks with a shield by ([\d.]+)%\.', [23], 5),
           (r'Increases damage and healing done by up to (\d+) for all magical spells and effects\.', [4, 5], 1)]
# Wowhead inventory slot -> (ItemType, HandType); 0 leaves the hand unset.
SLOTS = {1: (1, 0), 2: (2, 0), 3: (3, 0), 5: (5, 0), 20: (5, 0), 6: (8, 0), 7: (9, 0), 8: (10, 0), 9: (6, 0),
         10: (7, 0), 11: (11, 0), 12: (12, 0), 16: (4, 0), 13: (13, 2), 21: (13, 1), 22: (13, 3), 17: (13, 4),
         14: (13, 3), 23: (13, 3), 15: (14, 0), 25: (14, 0), 26: (14, 0), 28: (14, 0)}
# Weapon subclass -> WeaponType or, for ranged slots, RangedWeaponType.
WEAPONS = {0: 1, 1: 1, 4: 4, 5: 4, 6: 6, 7: 9, 8: 9, 10: 8, 13: 3, 15: 2}
RANGED = {2: 1, 18: 2, 3: 3, 16: 4, 19: 5}
RELICS = {8: 6, 7: 7, 9: 8}  # armor subclass of a relic -> RangedWeaponType
# Tooltip effect lines the row's stats already hold; anything else is unmodelled.
COVERED = [r'Improves your chance to get a critical strike by [\d.]+%\.', r'Improves your chance to hit by [\d.]+%\.',
           r'Increased Defense \+\d+\.', r'Reduces chance to be Dodged or Parried by [\d.]+%\.',
           r'Increases damage and healing done by magical spells and effects by up to \d+\.?',
           r'Increases healing done by up to \d+( and damage done by up to \d+ for all magical spells and effects)?\.?',
           r'Restores \+?\d+ (mana|health) per \d+ sec\.?', r'Your spells pierce \d+ Magical Resistance\.?',
           r'\+\d+ Attack Power\.', r'\+\d+ Block Value',
           r'Increases your chance to (Block attacks with a shield|Dodge an attack|Parry an attack) by [\d.]+%\.',
           r'Increases damage done by (Arcane|Fire|Frost|Holy|Nature|Shadow) spells and effects by up to \d+\.',
           r'Increases your attack speed and casting speed by [\d.]+%\.', r'Increased Feral Combat \+\d+\.']


def effect_lines(tooltip):
    """The green effect lines of a tooltip, as text, without their "Equip: " prefix."""
    lines = []
    for m in re.finditer(r'<span[^>]*class="q2"[^>]*>(.*?)</span>(?!</a>)', tooltip, re.S):
        text = html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip()
        if text:
            lines.append(re.sub(r'^Equip: ', '', text))
    return lines


def convert(row, tooltip):
    item_type, hand = SLOTS[row['slot']]
    item = {'id': row['id'], 'name': row['name'], 'type': item_type, 'reqLvl': row.get('reqlevel', 0), 'phase': 1,
            'quality': row['quality'], 'sources': [{'drop': {'otherName': SOURCE}}]}
    stats, mob, area, unmodelled = {}, {}, {}, []
    for field, value in row.items():
        if field in STATS and value:
            for stat in STATS[field]:
                stats[str(stat)] = value
    for line in effect_lines(tooltip):
        if m := re.fullmatch(r'\+(\d+) Attack Power against (\w+?)s?\.', line):
            mob.setdefault(MOB_TYPES[m[2].lower()], {}).update({'14': int(m[1]), '15': int(m[1])})
        elif m := re.fullmatch(r'Increases damage done to (\w+?)s? by magical spells and effects by up to (\d+)\.', line):
            mob.setdefault(MOB_TYPES[m[1].lower()], {})['5'] = int(m[2])
        elif m := re.fullmatch(r'\+(\d+) Attack Power\. In ([\w ]+?) areas, gain an additional (\d+) Attack Power\.', line):
            stats.update({'14': int(m[1]), '15': int(m[1])})
            area.setdefault(AREAS[m[2]], {}).update({'14': int(m[3]), '15': int(m[3])})
        elif (m := re.fullmatch(r'(.+\.) This effect is doubled in ([\w ]+?) areas\.', line)) and m[2] in AREAS:
            for pattern, ids, rating in PERCENT:
                if p := re.fullmatch(pattern, m[1]):
                    for stat in ids:
                        stats[str(stat)] = round(float(p[1]) * rating)
                        area.setdefault(AREAS[m[2]], {})[str(stat)] = round(float(p[1]) * rating)
                    break
            else:
                unmodelled.append(line)
        elif not any(re.fullmatch(p, line) for p in COVERED):
            unmodelled.append(line)
    scaling = {'ilvl': row['level'], 'stats': stats}
    if row['classs'] == 2:
        scaling.update(weaponDamageMin=row['dmgmin1'], weaponDamageMax=row['dmgmax1'], unroundedDps=row.get('dps', 0))
        item['weaponSpeed'] = row['speed']
        if item_type == 14:
            item['rangedWeaponType'] = RANGED[row['subclass']]
        else:
            item.update(weaponType=WEAPONS[row['subclass']], handType=hand)
    elif row['classs'] == 4:
        if row['subclass'] in (1, 2, 3, 4):
            item['armorType'] = row['subclass']
        elif row['subclass'] == 6:
            item.update(type=13, weaponType=7, handType=3)
        elif row['subclass'] in RELICS:
            item.update(type=14, rangedWeaponType=RELICS[row['subclass']])
        elif row['slot'] == 23:
            item.update(type=13, weaponType=5, handType=3)
    if mob:
        scaling['mobTypeStats'] = [{'mobTypes': [m], 'stats': s} for m, s in sorted(mob.items())]
        item['mobTypes'] = sorted(mob)
    if area:
        scaling['areaStats'] = [{'areaType': a, 'stats': s} for a, s in sorted(area.items())]
        item['areaTypes'] = sorted(area)
    item['scalingOptions'] = {'0': scaling}
    if row.get('reqclass'):
        item['classAllowlist'] = [c for c in (1, 2, 3, 4, 5, 7, 8, 9, 11) if row['reqclass'] & (1 << (c - 1))]
    if re.search(r'<br>Unique(-Equipped)?<', tooltip):
        item['unique'] = True
    if row.get('itemset'):
        m = re.search(r'item-set=%d/[^"]*"[^>]*>([^<]+)</a>' % row['itemset'], tooltip)
        item.update(setId=row['itemset'], setName=html.unescape(m[1]) if m else '')
    return item, unmodelled


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--folder', type=Path, default=Path.home() / '.cache/forever-arena/wowhead')
    ap.add_argument('--min-ilvl', type=int, default=60)
    args = ap.parse_args()
    rows = {r['id']: r for r in json.loads((args.folder / 'rows.json').read_text())}
    tooltips = {int(k): v for k, v in json.loads((args.folder / 'tooltips.json').read_text()).items() if v}
    known = {i['id'] for i in json.loads(DB.read_text())['items']}
    items, unmodelled = [], {}
    for item_id, row in sorted(rows.items()):
        if (item_id in known or row.get('slot') not in SLOTS or row.get('level', 0) < args.min_ilvl
                or row['name'].startswith(('[DNT]', 'Placeholder'))):
            continue
        if item_id not in tooltips:
            sys.exit(f'{row["name"]} ({item_id}) has no tooltip in {args.folder}; collect it first')
        item, lines = convert(row, tooltips[item_id])
        items.append(item)
        if lines:
            unmodelled[str(item_id)] = lines
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({'items': items, 'unmodelled': unmodelled}, indent=1) + '\n')
    print(f'{len(items)} items written to {OUT.relative_to(ROOT)}; {len(unmodelled)} have effects not modelled:')
    for item_id, lines in unmodelled.items():
        print(f'  {rows[int(item_id)]["name"]} ({item_id}): ' + ' | '.join(lines))


if __name__ == '__main__':
    main()
