"""Names of specific game content: abilities, talents, gear, enchants, consumables, races and professions.

The raid leader's prompts and messages may claim that a rival found a better rotation, talent build or gear set,
but never point an agent at a specific ability, talent or item: each agent forms its own theory. A run keeps
the names it checks against in game-names.json.
"""
import json
from pathlib import Path
import re

FILE = 'game-names.json'
# Words that name a stat, a resource or a kind of effect rather than one piece of game content, and words
# common enough in plain sentences that matching them would refuse ordinary prompts.
GENERIC = {'Agility', 'Strength', 'Stamina', 'Intellect', 'Spirit', 'Armor', 'Defense', 'Protection', 'Resistance', 'Health',
           'Mana', 'Rage', 'Energy', 'Focus', 'Speed', 'Haste', 'Precision', 'Power', 'Damage', 'Attack', 'Shoot', 'Throw',
           'Find', 'Beat', 'Claude', 'Gemini', 'Rival', 'Community', 'Theory', 'Opening', 'Rotation', 'Gear', 'Talents',
           'Execute'}  # the execute is also the fight's last phase


def _clean(name):
    name = str(name or '').strip()
    return name if len(name) >= 3 and name not in GENERIC else None


def collect(root, upstream):
    """Write the run's names: every ability in upstream's database, the class's talents and the run's catalog."""
    names = set()
    database = upstream / 'assets/database/db.json'
    if database.exists():
        names.update(_clean(spell.get('name')) for spell in json.loads(database.read_text()).get('spellIcons', []))
    for tree in json.loads((root / 'talents.json').read_text()):
        names.update(_clean(talent.get('fancyName')) for talent in tree.get('talents', []))
    catalog = json.loads((root / 'catalog.json').read_text())
    for items in (catalog.get('slots') or {}).values():
        names.update(_clean(item.get('name')) for item in items if len(str(item.get('name', '')).split()) >= 2)
    for enchants in (catalog.get('enchants') or {}).values():
        names.update(_clean(str(enchant.get('name', '')).split(' - ')[-1]) for enchant in enchants)
    for consumables in (catalog.get('consumables') or {}).values():
        names.update(_clean(item.get('name')) for item in consumables if len(str(item.get('name', '')).split()) >= 2)
    names.update(_clean(re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', race.removeprefix('Race'))) for race in catalog.get('races', []))
    names.update(_clean(profession) for profession in catalog.get('professions', []))
    names.discard(None)
    (root / FILE).write_text(json.dumps(sorted(names), ensure_ascii=False))
    return names


def named(root, text):
    """The specific names in text, matched as whole words with their capitalisation."""
    try:
        names = json.loads((Path(root) / FILE).read_text())
    except (OSError, ValueError):
        return []
    return sorted(name for name in names if name in text and re.search(rf'(?<!\w){re.escape(name)}(?!\w)', text))
