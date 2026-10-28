"""Commands for a round's leader: brief, submit the agents' prompts, watch the arena, message agents, report."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from arena import call, decode
from run_record import atomic_json, utc_now
from prompt_styles import validate_leader_prompts

SUBMITTED = 'submitted-prompts.json'


def load(path, default):
    try:
        return decode(Path(path).read_text())
    except (OSError, ValueError):
        return default


def minutes_since(stamp):
    if not stamp:
        return None
    return round((datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() / 60, 1)


def status(root):
    manifest = load(root / 'manifest.json', {})
    board = load(root / 'leaderboard.json', {})
    theories = load(root / 'theories.json', {}).get('agents', {})
    arena = load(root / 'arena.json', {})
    assigned = {}
    for entry in load(root / 'subagents.json', []):
        if entry.get('status') == 'fulfilled':
            value = entry.get('value')
            if isinstance(value, str) and value.startswith('{'):
                value = json.loads(value)
            assigned[entry.get('workspace')] = value.get('id') if isinstance(value, dict) else value
    states, best = board.get('agent_states', {}), board.get('best', {})
    alive = sorted((a for a, s in states.items() if s != 'Eliminated'), key=lambda a: -best[a]['mean_dps'])
    nudges = {}
    for row in arena.get('nudges', []):
        nudges.setdefault(row['agent'], []).append(row['message'])
    prompts = dict(zip(manifest.get('agents', []), manifest.get('prompt_variations', [])))
    agents = []
    for agent in manifest.get('agents', []):
        row = best.get(agent, {})
        agents.append({'agent': agent, 'agent_id': assigned.get(agent), 'state': states.get(agent, 'Starting'),
            'rank': alive.index(agent) + 1 if agent in alive else None,
            'scored': len(board.get('submissions', {}).get(agent, {})),
            'best_dps': round(row.get('mean_dps', 0), 2), 'gain_dps': round(row.get('paired_gain', 0), 2),
            'minutes_since_last_score': minutes_since(board.get('last_scored', {}).get(agent)),
            'theory': (theories.get(agent) or {}).get('text'), 'your_messages': nudges.get(agent, []),
            'prompt': prompts.get(agent, '')})
    done = bool(states) and all(s in ('Finished', 'Failed', 'Timed out', 'Eliminated') for s in states.values())
    return {'build': manifest.get('build'), 'baseline_dps': board.get('baseline_dps'),
            'elimination': (arena.get('elimination') or None), 'agents': agents, 'all_done': done,
            'note': 'Agents are ranked by best search-bank DPS among those not eliminated.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace', type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('brief', help='the build, ledger, prompt evidence, suggested plan and agent task')
    submit = commands.add_parser('prompts', help='submit one prompt per agent; the agents start when you do')
    submit.add_argument('file', type=Path)
    commands.add_parser('status', help='standings, theories, idle time and your messages so far')
    nudge = commands.add_parser('nudge', help='record a message to one agent and print its agent ID for agent_send')
    nudge.add_argument('agent')
    nudge.add_argument('message')
    report = commands.add_parser('report', help='final report on which prompts and messages moved agents')
    report.add_argument('message')
    args = parser.parse_args()
    workspace = args.workspace.resolve()
    root = workspace.parent
    if args.command == 'brief':
        print((workspace / 'brief.md').read_text())
    elif args.command == 'prompts':
        manifest = load(root / 'manifest.json', {})
        if manifest.get('tasks_ready'):
            raise ValueError('The agents have already started; their prompts can no longer change. Use ./lead nudge instead.')
        path = args.file if args.file.is_absolute() else workspace / args.file
        entries = validate_leader_prompts(decode(path.read_text()), manifest['agents'])
        # The launcher reads this file; the leader's own draft stays untouched.
        atomic_json(workspace / SUBMITTED, {'submitted_at': utc_now(), 'prompts': [
            {'agent': e['agent'], 'prompt': e['prompt'], 'style': e['style'], 'family': e['angle'],
             'claimed_target_pct': e['claimed_target_pct']} for e in entries]})
        print(json.dumps({'accepted': len(entries), 'note': 'The agents start shortly. Watch them with ./lead status.'}))
    elif args.command == 'status':
        print(json.dumps(status(root), indent=1))
    elif args.command == 'nudge':
        result = call(root, 'steer', {'agent': args.agent, 'message': args.message})
        if not result.get('agent_id'):
            result['note'] = 'This agent has no recorded subagent ID yet; send the message once it appears in ./lead status.'
        print(json.dumps(result, indent=1))
    else:
        print(json.dumps(call(root, 'leader_report', {'message': args.message}), indent=1))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        print(f'Leader: {exc}', file=sys.stderr)
        sys.exit(1)
