#!/usr/bin/env python3
"""Refresh profiles/gear-policy.json's crafter_only and closed_materials from Wowhead's Forever tooltips.

An item that binds when picked up and is only made by a profession can be worn only by a character with that
profession: nobody else can make it, and the crafter cannot trade it. An item whose every recipe needs a
material only a closed raid gives cannot be made yet. Upstream's database records how an item is made but
not how it binds or what its recipes take, so this reads both from Wowhead's Forever item and spell tooltips
and writes `crafter_only` (item id to profession) and `closed_materials` (item id to reason) for the engine,
leaving the policy's other settings alone.

    tools/crafter-policy.py [--threads 8]
"""
import argparse
import concurrent.futures
import json
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / 'profiles' / 'gear-policy.json'
DATABASE = ROOT / 'upstream' / 'assets' / 'database' / 'db.json'
TOOLTIP = 'https://nether.wowhead.com/forever/tooltip/item/{}'
SPELL_TOOLTIP = 'https://nether.wowhead.com/forever/tooltip/spell/{}'
# Materials only raids that have not opened give, by the raid. Enchanted Elementium Bar is made from Elementium
# Ore. Onyxia's Lair opens on 9 December, as do Hyjal Summit and Barrow Deeps, whose items disenchant into Malleable
# Essence of Nature; the others have no date.
CLOSED = {17011: 'Lava Core (Molten Core)', 17010: 'Fiery Core (Molten Core)', 17012: 'Core Leather (Molten Core)',
          17203: 'Sulfuron Ingot (Molten Core)', 18562: 'Elementium Ore (Blackwing Lair)',
          17771: 'Enchanted Elementium Bar (Blackwing Lair)', 19726: "Bloodvine (Zul'Gurub)",
          19774: "Souldarite (Zul'Gurub)", 19767: "Primal Bat Leather (Zul'Gurub)",
          19768: "Primal Tiger Leather (Zul'Gurub)", 15410: "Scale of Onyxia (Onyxia's Lair)",
          22682: 'Frozen Rune (Naxxramas)', 22373: 'Wartorn Leather Scrap (Naxxramas)',
          22374: 'Wartorn Chain Scrap (Naxxramas)', 22375: 'Wartorn Plate Scrap (Naxxramas)',
          22376: 'Wartorn Cloth Scrap (Naxxramas)',
          274030: 'Malleable Essence of Nature (Hyjal Summit and Barrow Deeps)'}


def binding(item):
    """Return how the item binds on Wowhead's Forever tooltip, or None when it cannot be read."""
    for attempt in range(4):
        out = subprocess.run(['curl', '-s', '-m', '20', '-A', 'Mozilla/5.0', TOOLTIP.format(item)],
                             capture_output=True, text=True).stdout
        try:
            data = json.loads(out)
        except ValueError:
            time.sleep(2 + 3 * attempt)
            continue
        tooltip = data.get('tooltip', '')
        return 'pickup' if 'Binds when picked up' in tooltip else 'other'
    return None


def reagents(spell):
    """Return the item ids a recipe takes, from its Wowhead Forever tooltip, or None when it cannot be read."""
    for attempt in range(4):
        out = subprocess.run(['curl', '-s', '-m', '20', '-A', 'Mozilla/5.0', SPELL_TOOLTIP.format(spell)],
                             capture_output=True, text=True).stdout
        try:
            tooltip = json.loads(out).get('tooltip', '')
        except ValueError:
            time.sleep(2 + 3 * attempt)
            continue
        part = tooltip.split('Reagents:', 1)[1] if 'Reagents:' in tooltip else ''
        return {int(item) for item in re.findall(r'/item=(\d+)', part)}
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args()
    crafted, recipes = {}, {}
    for item in json.loads(DATABASE.read_text())['items']:
        sources = item.get('sources', [])
        if sources and all('crafted' in source for source in sources):
            recipes[item['id']] = [source['crafted']['spellId'] for source in sources if source['crafted'].get('spellId')]
        professions = {source['crafted'].get('profession') for source in sources if 'crafted' in source}
        # Only an item every source of which is one profession's recipe is tied to that profession.
        if sources and len(professions) == 1 and all('crafted' in source for source in sources):
            crafted[item['id']] = professions.pop()
    with concurrent.futures.ThreadPoolExecutor(args.threads) as pool:
        bindings = dict(zip(crafted, pool.map(binding, crafted)))
    spells = sorted({spell for ids in recipes.values() for spell in ids})
    with concurrent.futures.ThreadPoolExecutor(args.threads) as pool:
        materials = dict(zip(spells, pool.map(reagents, spells)))
    unread = sorted(item for item, bind in bindings.items() if bind is None)
    unread += sorted(spell for spell, taken in materials.items() if taken is None)
    if unread:
        raise SystemExit(f'could not read {len(unread)} tooltips, such as {unread[:5]}; nothing written')
    policy = json.loads(POLICY.read_text())
    policy['crafter_only'] = {str(item): crafted[item] for item in sorted(crafted) if bindings[item] == 'pickup'}
    closed = {}
    for item, ids in sorted(recipes.items()):
        needs = [sorted(CLOSED[m] for m in materials[spell] if m in CLOSED) for spell in ids]
        if ids and all(needs):
            closed[str(item)] = 'its recipe needs ' + ', '.join(needs[0])
    policy['closed_materials'] = closed
    POLICY.write_text(json.dumps(policy, indent=1) + '\n')
    print(f'{len(policy["crafter_only"])} of {len(crafted)} crafted items bind to their crafter; '
          f'{len(closed)} of {len(recipes)} need a closed raid\'s material')


if __name__ == '__main__':
    main()
