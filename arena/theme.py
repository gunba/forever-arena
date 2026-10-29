"""How far a build has moved from its theme, compared with the run's starting build.

The evaluator enforces the identity bounds (talent points per tree, forbidden actions). This shows how much
of that room a build spends, and changes the bounds do not cover: a dual-wield build turned two-handed, or a
rotation rebuilt around other abilities. A search that improves by becoming a sibling build, or by dropping
the item or idea it was meant to build around, then stands out for review.
"""
import json
from pathlib import Path

from build_identity import _spell_ids, tree_points

WEAPON_TYPES = ('Dagger', 'Sword', 'Axe', 'Mace', 'Fist')
_SPELL_NAMES = {}


def spell_names(upstream):
    """Ability names by spell ID from upstream's database, loaded once."""
    if not _SPELL_NAMES:
        try:
            database = json.loads((Path(upstream) / 'assets/database/db.json').read_text())
            _SPELL_NAMES.update({spell['id']: spell['name'] for spell in database.get('spellIcons', []) if spell.get('name')})
        except (OSError, ValueError):
            _SPELL_NAMES[0] = ''
    return _SPELL_NAMES


def item_kinds(catalog):
    kinds = {}
    for items in (catalog.get('slots') or {}).values():
        kinds.update({item['id']: item.get('kind', '') for item in items})
    kinds.update({int(key): item.get('kind', '') for key, item in (catalog.get('equipped') or {}).items()})
    return kinds


def weapon_style(equipment, kinds):
    main = kinds.get((equipment[14] if len(equipment) > 14 else {}).get('id'), '')
    off = kinds.get((equipment[15] if len(equipment) > 15 else {}).get('id'), '')
    if main.startswith('TwoHand'):
        return 'two-hand'
    if any(kind in off for kind in WEAPON_TYPES):
        return 'dual wield'
    if 'Shield' in off:
        return 'one-hand and shield'
    return 'one-hand and off-hand item' if off else 'one-hand' if main else 'no weapon'


def compare(base, candidate, identity, tree_names, kinds, names):
    """The theme summary of candidate against base: talent trees, weapon style and the APL's abilities."""
    identity = identity or {}
    before, after = tree_points(base.get('talents', '')), tree_points(candidate.get('talents', ''))
    anchor = tree_points(identity['anchor_talents']) if identity.get('anchor_talents') else before
    floors = {row['tree']: row['points'] for row in identity.get('tree_floors', [])}
    caps = {row['tree']: row['points'] for row in identity.get('tree_caps', [])}
    slack = identity.get('tree_slack') or 0
    trees, toward = [], []
    for index in range(3):
        name = tree_names[index] if index < len(tree_names) else f'tree {index + 1}'
        limit = floors.get(index, caps.get(index))
        at_limit = (index in floors and after[index] <= floors[index]) or (index in caps and after[index] >= caps[index])
        trees.append({'tree': name, 'start': before[index], 'now': after[index], 'anchor': anchor[index], 'limit': limit,
                      'identity': index in floors, 'at_limit': bool(at_limit)})
        if index in caps and after[index] > anchor[index]:
            toward.append(name)
    moved = max(sum(max(0, anchor[i] - after[i]) for i in floors), sum(max(0, after[i] - anchor[i]) for i in caps))
    style_before, style_after = weapon_style(base.get('equipment', []), kinds), weapon_style(candidate.get('equipment', []), kinds)
    used_before, used_after = set(_spell_ids(base.get('rotation', {}))), set(_spell_ids(candidate.get('rotation', {})))
    label = lambda ids: sorted({names.get(spell, f'spell {spell}') for spell in ids})
    result = {'trees': trees, 'moved': moved, 'slack': slack, 'toward': toward,
              'weapons': [style_before, style_after] if style_before != style_after else None,
              'apl_added': label(used_after - used_before), 'apl_removed': label(used_before - used_after)}
    edge = bool(slack and moved >= slack) or result['weapons'] is not None
    result['level'] = 'edge' if edge else 'leaning' if moved else 'within'
    return result


def describe(summary):
    """One line for a card."""
    parts = []
    for tree in summary['trees']:
        if tree['now'] != tree['anchor'] or tree['at_limit']:
            parts.append(f"{tree['tree']} {tree['anchor']}→{tree['now']}" + (' (limit)' if tree['at_limit'] else ''))
    if summary['weapons']:
        parts.append(f"{summary['weapons'][0]} → {summary['weapons'][1]}")
    if summary['apl_added']:
        parts.append('APL adds ' + ', '.join(summary['apl_added'][:4]) + (' …' if len(summary['apl_added']) > 4 else ''))
    if summary['apl_removed']:
        parts.append('drops ' + ', '.join(summary['apl_removed'][:4]) + (' …' if len(summary['apl_removed']) > 4 else ''))
    return ' · '.join(parts) or 'unchanged: same talent trees, weapons and abilities'
