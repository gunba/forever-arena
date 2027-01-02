#!/usr/bin/env python3
"""A request's rotation as readable text: its pre-pull actions with their times, its priority list, its groups and its
value variables, one line each, with spells and items named from upstream's database. For handing a rotation to
Gunba (SecretProbe) and for reading a winner.

    tools/apl-text.py REQUEST.json [OUT.txt]

Values and actions the renderer has no word for are written as their field name with their arguments, ids named."""
import json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = json.loads((ROOT / 'build/db.json').read_text())
SPELLS = {s['id']: s['name'] for s in DB.get('spellIcons', []) if s.get('name')}
ITEMS = {i['id']: i['name'] for i in DB.get('items', [])}
ITEMS.update({c['id']: c['name'] for c in DB.get('consumables', []) if c.get('name')})
OPS = {'OpEq': '==', 'OpNe': '!=', 'OpGe': '>=', 'OpGt': '>', 'OpLe': '<=', 'OpLt': '<', 'OpAdd': '+', 'OpSub': '-',
       'OpMul': '*', 'OpDiv': '/'}
# Values with no arguments, by the word a reader knows them by.
BARE = {'currentRage': 'rage', 'currentEnergy': 'energy', 'currentMana': 'mana', 'currentManaPercent': 'mana%',
        'currentFocus': 'focus', 'currentTime': 'time', 'remainingTime': 'time_left',
        'remainingTimePercent': 'time_left%', 'numberTargets': 'targets', 'currentHealthPercent': 'health%',
        'gcdIsReady': 'gcd_ready', 'gcdTimeToReady': 'gcd_left', 'comboPoints': 'combo_points'}
# Values naming one spell or aura, by the function a reader knows them by.
ONE = {'auraIsActive': 'buff', 'auraRemainingTime': 'buff_left', 'auraNumStacks': 'stacks', 'auraIsInactive': 'no_buff',
       'spellTimeToReady': 'cd', 'spellCanCast': 'can_cast', 'spellIsReady': 'ready', 'spellCpm': 'casts_per_min',
       'spellFullCooldown': 'full_cd', 'dotIsActive': 'dot', 'dotRemainingTime': 'dot_left',
       'dotIsActiveOnAllTargets': 'dot_on_all', 'spellIsChanneling': 'channeling'}


def name(ref):
    """An action id ({spellId}, {itemId} or {otherId}, maybe with a tag) or an aura id as a name."""
    ref = ref.get('spellId') if isinstance(ref.get('spellId'), dict) else ref.get('auraId', ref)
    tag = f" (tag {ref['tag']})" if ref.get('tag') else ''
    if 'spellId' in ref:
        return SPELLS.get(ref['spellId'], f"spell {ref['spellId']}") + tag
    if 'itemId' in ref:
        return ITEMS.get(ref['itemId'], f"item {ref['itemId']}") + tag
    if 'otherId' in ref:
        return str(ref['otherId']) + tag
    return json.dumps(ref)


def args(body):
    """A value's or action's fields, ids named and nested values rendered."""
    parts = []
    for key, value in body.items():
        if isinstance(value, dict) and set(value) & {'spellId', 'itemId', 'otherId', 'auraId'}:
            parts.append(name(value))
        elif isinstance(value, dict) and len(value) == 1:
            parts.append(f'{key}={val(value)}')
        elif isinstance(value, list):
            parts.append(f'{key}=[{", ".join(val(v) if isinstance(v, dict) else json.dumps(v) for v in value)}]')
        else:
            parts.append(f'{key}={json.dumps(value)}')
    return ', '.join(parts)


def val(value):
    """A value or condition as text."""
    if not value:
        return 'always'
    (kind, body), = value.items()
    if kind in ('and', 'or'):
        parts = [val(v) for v in body.get('vals', [])]
        return '(' + f' {kind} '.join(parts) + ')' if len(parts) > 1 else (parts[0] if parts else 'always')
    if kind == 'not':
        return 'not ' + val(body.get('val'))
    if kind in ('cmp', 'math'):
        return f"{val(body.get('lhs'))} {OPS.get(body.get('op'), body.get('op'))} {val(body.get('rhs'))}"
    if kind == 'const':
        return str(body.get('val'))
    if kind in BARE:
        return BARE[kind]
    if kind in ONE and isinstance(body, dict):
        ref = body.get('spellId') or body.get('auraId')
        return f"{ONE[kind]}({name(ref) if ref else args(body)})"
    if kind == 'isExecutePhase':
        return f"execute_phase({body.get('threshold', '')})"
    if kind == 'variableRef':
        return f"var[{body.get('name')}]"
    if kind == 'sequenceIsComplete':
        return f"sequence_done({body.get('sequenceName')})"
    if kind in ('autoTimeToNext', 'autoTimeSinceLast'):
        return f"{'next_swing' if kind == 'autoTimeToNext' else 'since_swing'}({body.get('autoType', 'any')})"
    return f'{kind}({args(body) if isinstance(body, dict) else json.dumps(body)})'


def action(act):
    """An action, without its condition, as text."""
    act = {k: v for k, v in act.items() if k != 'condition'}
    if not act:
        return 'nothing'  # the web sim saves a line whose action was never chosen
    (kind, body), = act.items()
    if kind == 'castSpell':
        return 'cast ' + name(body)
    if kind in ('sequence', 'strictSequence'):
        return f"{kind} '{body.get('name', '')}': " + '; '.join(
            action(a) + (f" if {val(a['condition'])}" if a.get('condition') else '') for a in body.get('actions', []))
    if kind == 'groupReference':
        return f"group '{body.get('groupName')}'"
    if kind == 'resetSequence':
        return f"reset sequence '{body.get('sequenceName')}'"
    return f'{kind}({args(body) if isinstance(body, dict) else json.dumps(body)})'


def lines(rotation):
    out = []
    for i, entry in enumerate(rotation.get('prepullActions', [])):
        at = (entry.get('doAtValue') or {}).get('const', {}).get('val')
        out.append(f"PRE {i} at {at}: {action(entry['action'])} if {val(entry['action'].get('condition'))}"
                   + (' [hidden]' if entry.get('hide') else ''))
    for i, entry in enumerate(rotation.get('priorityList', [])):
        out.append(f"{i}: {action(entry['action'])} if {val(entry['action'].get('condition'))}" + (' [hidden]' if entry.get('hide') else ''))
    for group in rotation.get('groups', []):
        out.append(f"GROUP '{group.get('name')}': " + '; '.join(
            f"{action(a['action'])} if {val(a['action'].get('condition'))}" for a in group.get('actions', [])))
    for variable in rotation.get('valueVariables', []):
        out.append(f"VAR {variable.get('name')} = {val(variable.get('value'))}")
    return out


def main():
    request = json.loads(Path(sys.argv[1]).read_text())
    player = request['raid']['parties'][0]['players'][0]
    text = '\n'.join(lines(player['rotation'])) + '\n'
    waits = request.get('arenaWaits') or []
    text += ''.join(f"WAIT {name(w.get('spell', {}))}: {val(w['value']) if 'value' in w else str(w.get('seconds')) + ' s'}\n"
                    for w in waits)
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(text)
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
