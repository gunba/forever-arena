#!/usr/bin/env python3
"""Per-build ledger of numbered findings carried along a --continue-from lineage.

Each completed round adds one finding per distinct finalist (the idea, its paired
search-bank and independent holdout readings, and whether it was kept) and the
failed ideas that several agents tried. Entries are never edited or removed: a
correction is a new entry whose `refers_to` names the entry it revises. Every run
stores the ledger it started with in ledger.jsonl and LEDGER.md; the next round
copies those entries verbatim and appends the findings of the round before it.
"""
import argparse
from functools import lru_cache
import json
import math
import os
from pathlib import Path

from candidate_diff import summarize
from run_record import atomic_json, utc_now

UPSTREAM = Path(__file__).resolve().parents[1] / 'upstream'
FILENAME = 'ledger.jsonl'
RENDERED = 'LEDGER.md'
# Failed ideas listed per round, beyond the finalists.
REPEATED_FAILURES = 5
# Characters of ledger text placed in a task; the full ledger stays in the run directory. A whole task must fit in
# the 32,000 characters a subagent's task may hold, and the rest of it takes about 4,000.
TASK_LIMIT = 24000


def load(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def read_entries(run):
    path = Path(run) / FILENAME
    if not path.exists():
        return None
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@lru_cache(maxsize=1)
def _names():
    """Map spell and item IDs to display names from the simulator database."""
    data = load(UPSTREAM / 'assets/database/db.json', {}) or {}
    spells = {row['id']: row['name'] + (f" r{row['rank']}" if row.get('rank') else '')
              for row in data.get('spellIcons', []) if row.get('name')}
    items = {row['id']: row['name'] for row in data.get('items', []) if row.get('name')}
    return spells, items


def _annotate(value, key=None):
    """Return a display copy of a change value with spell and item IDs named."""
    spells, items = _names()
    if isinstance(value, dict):
        return {k: _annotate(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_annotate(v) for v in value]
    if isinstance(value, int) and not isinstance(value, bool) and key in ('spellId', 'itemId'):
        name = (spells if key == 'spellId' else items).get(value)
        return f'{value} {name}' if name else value
    return value


def _changes(run, row):
    """A candidate's changes: on the row in older runs, otherwise in its evaluation folder."""
    if row.get('changes') is not None:
        return row['changes']
    try:
        return json.loads((run / 'evaluations' / row['candidate_id'] / 'changes.json').read_text())
    except (KeyError, OSError, ValueError):
        return []


def describe(changes, limit=3):
    """Summarize candidate changes with spell and item names."""
    named = [{**change, 'before': _annotate(change['before'], change['where'].rpartition('/')[2]),
              'after': _annotate(change['after'], change['where'].rpartition('/')[2])} for change in changes]
    return summarize(named, limit)


def _clip(text, limit):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _reading(row, fights):
    if not isinstance(row, dict) or not isinstance(row.get('paired_gain'), (int, float)):
        return None
    se = row.get('paired_standard_error')
    return {'gain': round(row['paired_gain'], 3), 'se': round(se, 3) if isinstance(se, (int, float)) else None,
            'fights': row.get('fights') or fights}


def round_findings(run):
    """Return the unnumbered findings of one round, or [] if it has no scored work."""
    run = Path(run)
    manifest = load(run / 'manifest.json', {})
    board = load(run / 'leaderboard.json')
    if not manifest.get('agents') or not isinstance(board, dict):
        return []
    summary = load(run / 'summary.json', {}) or {}
    theories = (load(run / 'theories.json', {}) or {}).get('agents', {})
    baseline_id = (load(run / 'baseline-search.json', {}) or {}).get('candidate_id')
    fights, confirm_fights = manifest.get('fights'), manifest.get('confirm_fights')
    round_index = manifest.get('chain_round')
    submissions = board.get('submissions', {})
    rows = {}
    tried_by = {}
    for agent, entries in submissions.items():
        for identity, row in entries.items():
            rows.setdefault(identity, row)
            tried_by.setdefault(identity, []).append(agent)
    best = summary.get('search_best') or board.get('best') or {}
    raid_best = summary.get('raid_best') or {}
    confirmed = summary.get('confirmed') or {}
    # Every agent's raid-phase best is checked on independent fights too, without the finalists' familywise bound.
    raid_checks = summary.get('raid_checks') or {}
    winner = summary.get('winner') or {}
    finalists = {}
    for agent in manifest['agents']:
        for source in (best, raid_best):
            identity = (source.get(agent) or {}).get('candidate_id')
            if identity and identity != baseline_id and identity in rows and agent not in finalists.get(identity, []):
                finalists.setdefault(identity, []).append(agent)
    findings = []
    for identity, agents in finalists.items():
        row = rows[identity]
        holdout = next((confirmed[a] for a in agents if (confirmed.get(a) or {}).get('candidate_id') == identity), None)
        checked = holdout or next((raid_checks[a] for a in agents if (raid_checks.get(a) or {}).get('candidate_id') == identity), None)
        if winner.get('candidate_id') == identity:
            verdict, reason = 'kept', 'confirmed on independent fights and carried into the next round'
        elif holdout and holdout.get('confirmed_improvement'):
            verdict, reason = 'confirmed_not_kept', 'confirmed on independent fights, but a stronger finalist was carried; it may combine with the kept build'
        elif checked and not holdout:
            holdout = checked
            gain, se = checked.get('paired_gain'), checked.get('paired_standard_error') or 0
            if isinstance(gain, (int, float)) and gain - 1.96 * se > 0:
                verdict, reason = 'confirmed_not_kept', ('better than the starting build on independent fights (single comparison), '
                                                         'but not the round\'s winner; it may combine with the kept build')
            else:
                verdict, reason = 'rejected', 'not better than the starting build on independent fights'
        elif holdout:
            lower = holdout.get('familywise_lower_bound')
            bound = f' (adjusted lower bound {lower:+.2f} DPS)' if isinstance(lower, (int, float)) else ''
            verdict, reason = 'rejected', f'not confirmed on independent fights{bound}'
        else:
            verdict, reason = 'unchecked', 'no independent check: the search did not finish or the round was incomplete'
        notes = [_clip(row.get('rationale'), 160)] if row.get('rationale') else []
        theory = next((theories[a]['text'] for a in agents if isinstance(theories.get(a), dict)), '')
        findings.append({'kind': 'finding', 'round': round_index, 'run': run.name, 'agents': agents,
            'idea': '; '.join(notes), 'theory': _clip(theory, 240), 'changes': describe(_changes(run, row)),
            'search': _reading(row, fights), 'holdout': _reading(holdout, confirm_fights),
            'verdict': verdict, 'reason': reason, 'candidate_id': identity,
            'candidate_file': str(run / 'evaluations' / identity / 'candidate.json')})
    order = {'kept': 0, 'confirmed_not_kept': 1, 'rejected': 2, 'unchecked': 3}
    findings.sort(key=lambda f: (order[f['verdict']], -(f['holdout'] or f['search'] or {}).get('gain', 0)))
    failures = []
    for identity, agents in tried_by.items():
        row = rows[identity]
        gain, se = row.get('paired_gain'), row.get('paired_standard_error')
        if (identity in finalists or identity == baseline_id or len(agents) < 2 or not isinstance(gain, (int, float))
                or not isinstance(se, (int, float)) or not gain < -2 * se):
            continue
        failures.append((len(agents), -gain / se if se > 0 else math.inf, identity, agents, row))
    failures.sort(key=lambda item: (-item[0], -item[1]))
    for count, _, identity, agents, row in failures[:REPEATED_FAILURES]:
        findings.append({'kind': 'finding', 'round': round_index, 'run': run.name, 'agents': sorted(agents),
            'idea': _clip(row.get('rationale'), 160), 'theory': '', 'changes': describe(_changes(run, row)),
            'search': _reading(row, fights), 'holdout': None, 'verdict': 'rejected',
            'reason': f'lower DPS on the search bank; tried independently by {count} agents',
            'candidate_id': identity, 'candidate_file': str(run / 'evaluations' / identity / 'candidate.json')})
    return findings


def _append(entries, new):
    number = max((entry['n'] for entry in entries), default=0)
    for entry in new:
        number += 1
        entries.append({'n': number, 'recorded_at': utc_now(), **entry})
    return entries


def lineage(run, seen=None):
    """Return the ledger after `run`: the entries it started with plus its own findings."""
    run = Path(run).resolve()
    seen = set() if seen is None else seen
    if run in seen:
        raise ValueError('Cyclic search lineage')
    seen.add(run)
    entries = read_entries(run)
    if entries is None:
        parent = (load(run / 'manifest.json', {}) or {}).get('parent_run')
        entries = lineage(parent, seen) if parent and Path(parent).exists() else []
    if not any(entry.get('run') == run.name and entry.get('kind') == 'finding' for entry in entries):
        _append(entries, round_findings(run))
    return entries


def _comparable(parent, child):
    """Describe why readings before `child` are on a different footing, or return ''."""
    old, new = load(Path(parent) / 'manifest.json', {}), load(Path(child) / 'manifest.json', {})
    reasons = []
    if old.get('engine_sha256') and new.get('engine_sha256') and old['engine_sha256'] != new['engine_sha256']:
        reasons.append('simulator engine')
    before, after = load(Path(parent) / 'base-request.json', {}), load(Path(child) / 'base-request.json', {})
    if (before.get('encounter') or {}).get('duration') != (after.get('encounter') or {}).get('duration'):
        reasons.append('encounter duration')
    return ' and '.join(reasons)


def start_run(root, parent):
    """Write the ledger a new run starts with and return the text to place in its tasks."""
    root = Path(root)
    entries = lineage(parent) if parent else []
    if parent and entries:
        changed = _comparable(parent, root)
        if changed:
            last = max(entry['n'] for entry in entries)
            _append(entries, [{'kind': 'correction', 'round': (load(root / 'manifest.json', {}) or {}).get('chain_round'),
                'run': root.name, 'refers_to': list(range(1, last + 1)),
                'reason': f'the {changed} changed at this round; entries 1–{last} were measured before the change, so treat their readings as indications, not current measurements'}])
    write(root, entries)
    return render_task(entries)


def write(root, entries):
    root = Path(root)
    (root / FILENAME).write_text(''.join(json.dumps(entry, ensure_ascii=False) + '\n' for entry in entries))
    (root / RENDERED).write_text(render(entries) + '\n')


def _fmt(reading, label):
    if not reading:
        return ''
    se = f" ± {reading['se']:.2f}" if reading.get('se') is not None else ''
    fights = f" ({reading['fights']:,} fights)" if reading.get('fights') else ''
    return f"{label} {reading['gain']:+.2f}{se} DPS{fights}"


VERDICTS = {'kept': 'KEPT', 'confirmed_not_kept': 'CONFIRMED, NOT KEPT', 'rejected': 'REJECTED', 'unchecked': 'UNCHECKED'}


def line(entry):
    if entry['kind'] == 'correction':
        refers = entry['refers_to'] if isinstance(entry['refers_to'], list) else [entry['refers_to']]
        target = f"entries {refers[0]}–{refers[-1]}" if len(refers) > 2 else ' and '.join(f'#{n}' for n in refers)
        return f"{entry['n']}. CORRECTION to {target} (round {entry.get('round') or '?'}): {entry['reason']}"
    parts = [f"{entry['n']}. r{entry.get('round') or '?'} {', '.join(entry['agents'])}"]
    if entry.get('idea'):
        parts.append(f"idea: {entry['idea']}")
    if entry.get('theory'):
        parts.append(f"theory: {entry['theory']}")
    parts.append(f"changes: {entry['changes']}")
    readings = ', '.join(x for x in (_fmt(entry.get('search'), 'search'), _fmt(entry.get('holdout'), 'holdout')) if x)
    if readings:
        parts.append(readings)
    parts.append(f"{VERDICTS[entry['verdict']]}: {entry['reason']}")
    return ' · '.join(parts)


HEADER = ('Numbered findings from earlier rounds of this build. Readings are paired DPS differences from that round\'s '
          'starting build ± one standard error; holdout readings use independent fights. The ledger is append-only: a '
          'correction is a new entry pointing back. Build on kept ideas, try combining confirmed ideas that were not kept, '
          'and do not repeat a rejected idea without a reason to expect a different result.')


def render(entries):
    if not entries:
        return '# Build ledger\n\nNo earlier rounds in this lineage.'
    return '# Build ledger\n\n' + HEADER + '\n\n' + '\n'.join(line(entry) for entry in entries)


def render_task(entries, limit=TASK_LIMIT, path_hint=None):
    """Return the ledger for a task, eliding the oldest rejected findings if it exceeds `limit` characters."""
    if not entries:
        return ''
    lines = [line(entry) for entry in entries]
    text = '\n'.join(lines)
    if len(text) > limit:
        latest = max((entry.get('round') or 0) for entry in entries)
        keep = [entry['kind'] == 'correction' or entry.get('verdict') in ('kept', 'confirmed_not_kept')
                or (entry.get('round') or 0) >= latest - 1 for entry in entries]
        omitted = [entry['n'] for entry, kept in zip(entries, keep) if not kept]
        lines = [text for text, kept in zip(lines, keep) if kept]
        while len('\n'.join(lines)) > limit:
            dropped = next((entry['n'] for entry in entries if entry['n'] not in omitted and
                            entry['kind'] == 'finding' and entry.get('verdict') != 'kept'), None)
            if dropped is None:
                break
            omitted.append(dropped)
            lines = [line(entry) for entry in entries if entry['n'] not in omitted]
        where = f' in {path_hint}' if path_hint else f' in {RENDERED} of this run'
        text = '\n'.join(lines) + f'\n({len(omitted)} older rejected or unchecked findings are omitted here; the full ledger is{where}.)'
    return HEADER + '\n' + text


def correct(run, refers, reason):
    """Append a correction to a run's ledger; the next round in the lineage carries it."""
    run = Path(run)
    entries = read_entries(run)
    if entries is None:
        raise ValueError('This run has no ledger')
    numbers = {entry['n'] for entry in entries}
    if not refers or not set(refers) <= numbers:
        raise ValueError('A correction must refer to existing entries')
    if not reason.strip():
        raise ValueError('A correction needs a reason')
    _append(entries, [{'kind': 'correction', 'round': (load(run / 'manifest.json', {}) or {}).get('chain_round'),
                       'run': run.name, 'refers_to': sorted(refers), 'reason': ' '.join(reason.split())}])
    write(run, entries)
    return entries[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    show = commands.add_parser('show', help='print the ledger after a run, including its own findings')
    show.add_argument('run', type=Path)
    fix = commands.add_parser('correct', help='append a correction to a run\'s ledger')
    fix.add_argument('run', type=Path)
    fix.add_argument('--refers', type=int, action='append', required=True, help='entry number; repeat for several')
    fix.add_argument('--reason', required=True)
    args = parser.parse_args()
    if args.command == 'show':
        print(render(lineage(args.run)))
    else:
        print(line(correct(args.run, args.refers, args.reason)))


if __name__ == '__main__':
    main()
