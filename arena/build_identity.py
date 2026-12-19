"""Keep a search on its build: talent bounds anchored to the lineage's first build, and forbidden actions.

A profile's identity names its identity talent trees and the points they started with. Identity trees keep
at least their anchored points less a small slack, and every other tree may gain at most that slack, so
points cannot drift into another specialization a few at a time, round after round. Some builds also forbid
actions that would turn them into a sibling build (a ranged Hunter that starts weaving melee).
"""

TREE_NAMES_FALLBACK = ('first tree', 'second tree', 'third tree')
WEAPON_TYPES = ('Dagger', 'Sword', 'Axe', 'Mace', 'Fist')
MAIN_HAND, OFF_HAND = 14, 15


def tree_points(talents):
    return [sum(int(c) for c in part if c.isdigit()) for part in (talents.split('-') + ['', '', ''])[:3]]


def anchored(identity, anchor_talents, slack):
    """Recompute the floors and caps of an identity for another anchor or slack, keeping which trees have a floor,
    which have a cap and which are free. A bound marked fixed keeps its points whatever the anchor."""
    points = tree_points(anchor_talents)
    def bound(row, points_for):
        if row.get('fixed'):return {**row, 'anchor': points[row['tree']]}
        return {'tree': row['tree'], 'points': points_for(row['tree']), 'anchor': points[row['tree']]}
    return {**identity, 'anchor_talents': anchor_talents, 'tree_slack': slack,
            'tree_floors': [bound(row, lambda i: max(0, points[i] - slack)) for row in identity.get('tree_floors', [])],
            'tree_caps': [bound(row, lambda i: points[i] + slack) for row in identity.get('tree_caps', [])]}


def validate_talents(identity, talents, tree_names=TREE_NAMES_FALLBACK):
    if not identity:return
    points = tree_points(talents)
    for floor in identity.get('tree_floors', []):
        if points[floor['tree']] < floor['points']:
            raise ValueError(f"Keep at least {floor['points']} points in {tree_names[floor['tree']]}: this search must stay this build "
                             f"(its lineage started with {floor['anchor']} there), not drift toward another specialization")
    for cap in identity.get('tree_caps', []):
        if points[cap['tree']] > cap['points']:
            raise ValueError(f"At most {cap['points']} points in {tree_names[cap['tree']]}: moving points into another specialization's "
                             f"tree copies that build instead of improving this one (its lineage started with {cap['anchor']} there)")


def _spell_ids(value, keys=('spellId', 'spell_id')):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in keys and isinstance(item, int):yield item
            else:yield from _spell_ids(item, keys)
    elif isinstance(value, list):
        for item in value:yield from _spell_ids(item, keys)


# Units a cast may name and still go where the game's own button sends it.
OWN_TARGETS = {'CurrentTarget', 'Self', 'Unknown', ''}


def _aimed_elsewhere(value, spells=None):
    """The first action in value that casts on a unit other than the current target or the player (castSpell with
    such a target, or multidot), as its spell id, or None; with spells, only casts of those spell ids count."""
    if isinstance(value, dict):
        cast = value.get('castSpell')
        if isinstance(cast, dict) and (cast.get('target') or {}).get('type', '') not in OWN_TARGETS:
            spell = (cast.get('spellId') or {}).get('spellId', 0)
            if spells is None or spell in spells:return spell
        if 'multidot' in value:
            spell = ((value['multidot'] or {}).get('spellId') or {}).get('spellId', 0)
            if spells is None or spell in spells:return spell
        for item in value.values():
            found = _aimed_elsewhere(item, spells)
            if found is not None:return found
    elif isinstance(value, list):
        for item in value:
            found = _aimed_elsewhere(item, spells)
            if found is not None:return found
    return None


def validate_forbidden(identity, rotation):
    """Reject a rotation that names an action the build may not use, before it is simulated. A rule forbids
    spells (spell_ids, which also covers reading an aura of that id), the use of items (item_ids), with
    other_targets casts aimed at any unit but the current target or the player, which a player's button cannot do
    (a change of target stays allowed), and with aimed_spell_ids such casts of those spells alone."""
    for rule in (identity or {}).get('forbidden_actions', []):
        used = set(_spell_ids(rotation)) & set(rule.get('spell_ids', []))
        if used:raise ValueError(f"This build cannot use {rule['name']} (spell {min(used)})")
        used = set(_spell_ids(rotation, ('itemId', 'item_id'))) & set(rule.get('item_ids', []))
        if used:raise ValueError(f"This build cannot use {rule['name']} (item {min(used)})")
        if rule.get('other_targets'):
            spell = _aimed_elsewhere(rotation)
            if spell is not None:raise ValueError(f"This build cannot use {rule['name']} (spell {spell})")
        if rule.get('aimed_spell_ids'):
            spell = _aimed_elsewhere(rotation, set(rule['aimed_spell_ids']))
            if spell is not None:raise ValueError(f"This build cannot use {rule['name']} (spell {spell})")


def validate_actions(identity, result):
    """Reject a result in which the player used a forbidden action anyway (a proc or an automatic attack)."""
    if not identity:return
    players = result.get('raidMetrics', {}).get('parties', [{}])[0].get('players', [{}])
    actions = players[0].get('actions', []) if players else []
    for rule in identity.get('forbidden_actions', []):
        casts = sum(target.get('casts', 0) for action in actions for target in action.get('targets', [])
                    if action.get('id', {}).get('spellId') in rule.get('spell_ids', [])
                    or action.get('id', {}).get('itemId') in rule.get('item_ids', [])
                    or (rule.get('white_melee') and action.get('id', {}).get('otherId') == 'OtherActionAttack'))
        if casts:raise ValueError(f"This build cannot use {rule['name']}")


def weapon_style(equipment, kinds):
    """The build's weapon style from the item kinds of its main and off hand."""
    main = kinds.get((equipment[MAIN_HAND] if len(equipment) > MAIN_HAND else {}).get('id'), '')
    off = kinds.get((equipment[OFF_HAND] if len(equipment) > OFF_HAND else {}).get('id'), '')
    if main.startswith('TwoHand'):
        return 'two-hand'
    if any(kind in off for kind in WEAPON_TYPES):
        return 'dual wield'
    if 'Shield' in off:
        return 'one-hand and shield'
    return 'one-hand and off-hand item' if off else 'one-hand' if main else 'no weapon'


def validate_weapons(identity, equipment, kinds):
    """Reject gear that changes the weapon style the build is defined by (a dual-wield Fury build)."""
    required = (identity or {}).get('weapon_style')
    if required and weapon_style(equipment, kinds) != required:
        raise ValueError(f'This build must stay {required}: its weapons are now {weapon_style(equipment, kinds)}')


def describe(identity, tree_names=TREE_NAMES_FALLBACK):
    if not identity:return ''
    parts = []
    if identity.get('tree_floors'):
        parts.append('keep ' + ' and '.join(f"at least {x['points']} points in {tree_names[x['tree']]}" for x in identity['tree_floors']))
    if identity.get('tree_caps'):
        parts.append('put at most ' + ', '.join(f"{x['points']} in {tree_names[x['tree']]}" for x in identity['tree_caps']))
    for rule in identity.get('forbidden_actions', []):
        parts.append(f"never use {rule['name']}")
    if identity.get('weapon_style'):
        parts.append(f"stay {identity['weapon_style']}")
    return '; '.join(parts) + '.' if parts else ''
