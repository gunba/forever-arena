"""Keep a search on its build: talent bounds anchored to the lineage's first build, and forbidden actions.

A profile's identity names its identity talent trees and the points they started with. Identity trees keep
at least their anchored points less a small slack, and every other tree may gain at most that slack, so
points cannot drift into another specialization a few at a time, round after round. Some builds also forbid
actions that would turn them into a sibling build (a ranged Hunter that starts weaving melee).
"""

TREE_NAMES_FALLBACK = ('first tree', 'second tree', 'third tree')


def tree_points(talents):
    return [sum(int(c) for c in part if c.isdigit()) for part in (talents.split('-') + ['', '', ''])[:3]]


def anchored(identity, anchor_talents, slack):
    """Recompute the floors and caps of an identity for another anchor or slack, keeping its identity trees."""
    points = tree_points(anchor_talents)
    trees = [floor['tree'] for floor in identity.get('tree_floors', [])]
    return {**identity, 'anchor_talents': anchor_talents, 'tree_slack': slack,
            'tree_floors': [{'tree': i, 'points': max(0, points[i] - slack), 'anchor': points[i]} for i in trees],
            'tree_caps': [{'tree': i, 'points': points[i] + slack, 'anchor': points[i]} for i in range(3) if i not in trees]}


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


def _spell_ids(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('spellId', 'spell_id') and isinstance(item, int):yield item
            else:yield from _spell_ids(item)
    elif isinstance(value, list):
        for item in value:yield from _spell_ids(item)


def validate_forbidden(identity, rotation):
    """Reject a rotation that names an action the build may not use, before it is simulated."""
    for rule in (identity or {}).get('forbidden_actions', []):
        used = set(_spell_ids(rotation)) & set(rule['spell_ids'])
        if used:raise ValueError(f"This build cannot use {rule['name']} (spell {min(used)})")


def validate_actions(identity, result):
    """Reject a result in which the player used a forbidden action anyway (a proc or an automatic attack)."""
    if not identity:return
    players = result.get('raidMetrics', {}).get('parties', [{}])[0].get('players', [{}])
    actions = players[0].get('actions', []) if players else []
    for rule in identity.get('forbidden_actions', []):
        casts = sum(target.get('casts', 0) for action in actions for target in action.get('targets', [])
                    if action.get('id', {}).get('spellId') in rule['spell_ids']
                    or (rule.get('white_melee') and action.get('id', {}).get('otherId') == 'OtherActionAttack'))
        if casts:raise ValueError(f"This build cannot use {rule['name']}")


def describe(identity, tree_names=TREE_NAMES_FALLBACK):
    if not identity:return ''
    parts = []
    if identity.get('tree_floors'):
        parts.append('keep ' + ' and '.join(f"at least {x['points']} points in {tree_names[x['tree']]}" for x in identity['tree_floors']))
    if identity.get('tree_caps'):
        parts.append('put at most ' + ', '.join(f"{x['points']} in {tree_names[x['tree']]}" for x in identity['tree_caps']))
    for rule in identity.get('forbidden_actions', []):
        parts.append(f"never use {rule['name']}")
    return '; '.join(parts) + '.' if parts else ''
