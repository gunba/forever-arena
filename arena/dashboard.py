#!/usr/bin/env python3
"""Serve the arena's runs to the dashboard. Read-only, apart from the suite pause control."""
import argparse
from collections import OrderedDict, defaultdict
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import threading
import time
from urllib.parse import parse_qs, urlparse

import activity
from paths import RUNS
import theme
import transcripts
from build_identity import describe
from candidate_diff import brief, summarize
import prompt_experiment
import prompt_styles
from run_record import atomic_json, observed_status, utc_now

HERE = Path(__file__).resolve().parent
ASSETS = HERE / 'dashboard'
PROMPT_HISTORY = Path(os.environ.get('FOREVER_ARENA_PROMPT_HISTORY') or HERE.parent / 'docs/prompt-results.jsonl')
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.css': ('app.css', 'text/css; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/fonts/AtkinsonHyperlegible-Regular.woff2': ('fonts/AtkinsonHyperlegible-Regular.woff2', 'font/woff2'),
          '/fonts/AtkinsonHyperlegible-Bold.woff2': ('fonts/AtkinsonHyperlegible-Bold.woff2', 'font/woff2')}
# Kept in step with suite.py, whose coordinators hold new builds and rounds while it exists.
PAUSE_FILE = 'pause.json'
SUITE_FORMAT = 'dps-agent-suite-v1'
# Event kinds shown in the run's log, newest last.
LOG_KINDS = {'candidate_result', 'candidate_failed', 'agent_theory', 'agent_plateau', 'agent_finish', 'search_status', 'leader_nudge',
             'leader_report', 'sudden_death', 'confirmation_result', 'agent_report', 'baseline_complete', 'winner_stage',
             'winner_stage_result'}


# Large parsed files, most recently used last. A parsed leaderboard takes several times its file size, and the service
# is capped at 1 GB, so only PARSED_BYTES of files are kept and each file is parsed by one request at a time.
_PARSED = OrderedDict()
PARSED_BYTES = 48 * 1024 * 1024
AGENT_SCORES = 150
_PARSING = threading.Lock()


def load(path, default=None):
    """A JSON file, parsed again only when it changes: a 30-agent leaderboard runs to tens of megabytes."""
    try:
        status = path.stat()
        # Parsing a file this large would take most of the service's memory on its own (a 150 MB leaderboard of
        # one early run); its page shows what the smaller files hold.
        if status.st_size > 64 * 1024 * 1024:
            return default
        if status.st_size <= 1024 * 1024:
            return json.loads(path.read_text())
        key, stamp = str(path), (status.st_mtime_ns, status.st_size)
        with _PARSING:
            cached = _PARSED.get(key)
            if cached and cached[0] == stamp:
                _PARSED.move_to_end(key)
                return cached[1]
            _PARSED.pop(key, None)
            value = json.loads(path.read_text())
            _PARSED[key] = (stamp, value)
            while len(_PARSED) > 1 and sum(entry[0][1] for entry in _PARSED.values()) > PARSED_BYTES:
                _PARSED.popitem(last=False)
        return value
    except (OSError, ValueError):
        return default


def tail(path, size=2 * 1024 * 1024):
    """Complete JSON records from the end of an append-only log."""
    try:
        with path.open('rb') as stream:
            end = stream.seek(0, 2)
            stream.seek(max(0, end - size))
            if end > size:
                stream.readline()
            lines = stream.read().splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def runs(root):
    return {child.name: child for child in sorted(root.iterdir())
            if child.is_dir() and not child.is_symlink() and (child / 'manifest.json').exists()}


def run_state(folder):
    status = observed_status(load(folder / 'status.json', {})) or {}
    live = status.get('state') in ('Running', 'Evaluating') and status.get('liveness') == 'alive'
    return status, live


def run_list(available):
    rows = []
    for name, folder in available.items():
        manifest = load(folder / 'manifest.json', {})
        status, live = run_state(folder)
        # arena.json carries the phase too; a finished run's leaderboard can be 150 MB, and this list is polled.
        board = load(folder / 'arena.json', {}) or {}
        suite = manifest.get('format') == SUITE_FORMAT
        prefix = name.partition('--')[0] if '--' in name else None
        rows.append({'id': name, 'kind': 'suite' if suite else 'run', 'build': manifest.get('build'),
                     'round': manifest.get('chain_round'), 'agents': len(manifest.get('agents') or []),
                     'state': status.get('state', 'Unknown'), 'live': live, 'phase': board.get('phase'),
                     'suite': prefix if prefix in available else None,
                     'updated': (folder / 'status.json').stat().st_mtime if (folder / 'status.json').exists() else 0})
    return sorted(rows, key=lambda row: (not row['live'], row['kind'] != 'suite', -row['updated']))


def assigned_ids(folder):
    result = {}
    for entry in load(folder / 'subagents.json', []) or []:
        if entry.get('status') == 'fulfilled':
            value = entry.get('value')
            if isinstance(value, str) and value.startswith('{'):
                value = json.loads(value)
            result[entry.get('workspace')] = value.get('id') if isinstance(value, dict) else value
    return result


def standings(board):
    states, best, submissions = board.get('agent_states', {}), board.get('best', {}), board.get('submissions', {})
    scored = [a for a, s in states.items() if s != 'Failed' and submissions.get(a)]
    return sorted(scored, key=lambda a: (-best[a]['mean_dps'], len(submissions[a]), a))


def log_line(row):
    kind, agent = row.get('kind'), row.get('agent')
    base = {'kind': kind, 'agent': agent, 'at': row.get('recorded_at'), 't': row.get('elapsed_seconds')}
    if kind == 'candidate_result':
        return {**base, 'gain': row.get('paired_gain'), 'se': row.get('paired_standard_error'), 'dps': row.get('mean_dps'),
                'note': (row.get('rationale') or '')[:200], 'eligible': row.get('promotion_eligible', True),
                'cached': row.get('cached'), 'phase': row.get('phase')}
    if kind == 'candidate_failed':
        return {**base, 'text': (row.get('error') or '')[:300]}
    if kind == 'agent_theory':
        return {**base, 'text': row.get('theory')}
    if kind in ('agent_plateau', 'agent_finish'):
        return {**base, 'text': row.get('reason', '')[:300]}
    if kind == 'search_status':
        return {**base, 'text': row.get('state')}
    if kind == 'winner_stage':
        return base
    if kind == 'winner_stage_result':
        gain, se = row.get('gain_over_previous'), row.get('standard_error')
        text = ('no new build' if gain is None else f'{gain:+.2f} ± {se:.2f} DPS over its winning build on the independent fights, '
                + ('adopted' if row.get('adopted') else 'not adopted'))
        return {**base, 'text': text}
    if kind == 'leader_nudge':
        return {**base, 'text': row.get('message'), 'style': row.get('style')}
    if kind in ('leader_report', 'agent_report'):
        return {**base, 'text': row.get('message')}
    if kind == 'sudden_death':
        return {**base, 'finalists': row.get('finalists'), 'eliminated': row.get('eliminated')}
    if kind == 'confirmation_result':
        return {**base, 'gain': row.get('paired_gain'), 'se': row.get('paired_standard_error'),
                'confirmed': row.get('confirmed_improvement')}
    if kind == 'baseline_complete':
        return {**base, 'dps': row.get('mean_dps')}
    return None


ACTIVITY = activity.Registry()
UPSTREAM = HERE.parent / 'upstream'
THEMES = {}


def changes_of(folder, row):
    """A scored candidate's changes from the starting build (on the row in older runs)."""
    if not row:
        return []
    if row.get('changes') is not None:
        return row['changes']
    identity = row.get('candidate_id', '')
    return load(folder / 'evaluations' / identity / 'changes.json', []) if re.fullmatch(r'[a-f0-9]{64}', identity) else []


def theme_of(folder, row):
    """Theme drift of a scored build against the run's starting build, cached by candidate."""
    identity = row.get('candidate_id') if row else None
    if not identity:
        return None
    key = (str(folder), identity)
    if key not in THEMES:
        rules = load(folder / 'rules.json', {}) or {}
        base, candidate = load(folder / 'baseline-candidate.json', None), load(folder / 'evaluations' / identity / 'candidate.json', None)
        if not base or not candidate:
            return None
        if (str(folder), 'kinds') not in THEMES:
            THEMES[(str(folder), 'kinds')] = theme.item_kinds(load(folder / 'catalog.json', {}) or {})
        summary = theme.compare(base, candidate, rules.get('identity'), rules.get('tree_names') or [],
                                THEMES[(str(folder), 'kinds')], theme.spell_names(UPSTREAM))
        THEMES[key] = {**summary, 'text': theme.describe(summary)}
    return THEMES[key]


class EvaluatorFlags:
    """Per-agent rejections from a run's metrics log, read incrementally."""

    def __init__(self):
        self.state = {}
        self.lock = threading.Lock()

    def get(self, folder):
        path = folder / 'metrics.jsonl'
        with self.lock:
            entry = self.state.setdefault(str(folder), {'offset': 0, 'rest': b'', 'inode': None, 'rejected': defaultdict(list)})
            try:
                status = path.stat()
            except OSError:
                return entry['rejected']
            if status.st_ino != entry['inode'] or status.st_size < entry['offset']:
                entry.update(offset=0, rest=b'', inode=status.st_ino, rejected=defaultdict(list))
            # A run's log reaches tens of megabytes of progress records; it is read in pieces, and only rejection
            # records are parsed.
            with path.open('rb') as stream:
                stream.seek(entry['offset'])
                while data := stream.read(4 * 1024 * 1024):
                    entry['offset'] += len(data)
                    lines = (entry['rest'] + data).split(b'\n')
                    entry['rest'] = lines.pop()
                    for line in lines:
                        if b'"candidate_failed"' not in line:
                            continue
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if row.get('kind') == 'candidate_failed' and row.get('agent') not in (None, 'coordinator'):
                            entry['rejected'][row['agent']].append({'at': row.get('recorded_at'),
                                                                    'text': (row.get('error') or '')[:400]})
            return entry['rejected']


EVALUATOR_FLAGS = EvaluatorFlags()


def run_view(folder):
    manifest = load(folder / 'manifest.json', {})
    status, live = run_state(folder)
    board = load(folder / 'leaderboard.json', {}) or {}
    arena = load(folder / 'arena.json', {}) or {}
    theories = (load(folder / 'theories.json', {}) or {}).get('agents', {})
    summary = load(folder / 'summary.json', {}) or {}
    rules = load(folder / 'rules.json', {}) or {}
    request = load(folder / 'base-request.json', {}) or {}
    try:
        player = request['raid']['parties'][0]['players'][0]
    except (KeyError, IndexError, TypeError):
        player = {}
    ids = assigned_ids(folder)
    prompts, meta = manifest.get('prompt_variations') or [], manifest.get('prompt_metadata') or []
    states, best, submissions = board.get('agent_states', {}), board.get('best', {}), board.get('submissions', {})
    ranked = standings(board) if board else []
    nudges = defaultdict(int)
    for row in arena.get('nudges', []):
        nudges[row['agent']] += 1
    checks, confirmed = summary.get('raid_checks') or {}, summary.get('confirmed') or {}
    winner = (summary.get('winner') or {}).get('agent')
    rejected = EVALUATOR_FLAGS.get(folder)
    now = time.monotonic()
    agents = []
    for index, agent in enumerate(manifest.get('agents') or []):
        row = best.get(agent) or {}
        info = meta[index] if index < len(meta) else {}
        theory = theories.get(agent) or {}
        check, final = checks.get(agent) or {}, confirmed.get(agent) or {}
        scores = list(submissions.get(agent, {}).values())
        last = max(scores, key=lambda score: score.get('evaluations_used', 0)) if scores else None
        follower = ACTIVITY.get(folder, agent, now)
        unpromotable = [score for score in scores if not score.get('promotion_eligible', True)]
        agents.append({
            'id': agent, 'state': states.get(agent, 'Starting'), 'assigned': agent in ids,
            'prompt': prompts[index] if index < len(prompts) else '', 'style': info.get('style'),
            'family': info.get('angle'), 'claim': info.get('claimed_target_pct'),
            'best_dps': row.get('mean_dps'), 'gain': row.get('paired_gain'), 'se': row.get('paired_standard_error'),
            'scored': len(submissions.get(agent, {})), 'last_scored': (board.get('last_scored') or {}).get(agent),
            'place': ranked.index(agent) + 1 if agent in ranked else None,
            'theory': theory.get('text'), 'theory_revisions': theory.get('revisions', 0), 'nudges': nudges[agent],
            'best_changes': brief(changes_of(folder, row)) if row else [],
            'last': {'dps': last.get('mean_dps'), 'gain': last.get('paired_gain'), 'note': (last.get('rationale') or '')[:240],
                     'changes': brief(changes_of(folder, last), 3), 'eligible': last.get('promotion_eligible', True),
                     'review': last.get('promotion_note', ''),
                     'is_best': bool(row) and last.get('candidate_id') == row.get('candidate_id')} if last else None,
            'last_scored_at': (board.get('last_scored') or {}).get(agent),
            'rejections': len(rejected.get(agent, [])), 'last_rejection': (rejected.get(agent) or [None])[-1],
            'unpromotable': len(unpromotable), 'activity': follower.summary() if follower else None,
            'theme': theme_of(folder, row),
            'finalist': agent in (board.get('finalists') or []), 'winner': agent == winner,
            'check': {'gain': check.get('paired_gain'), 'se': check.get('paired_standard_error')} if check else None,
            'final': {'gain': final.get('paired_gain'), 'se': final.get('paired_standard_error'),
                      'lower': final.get('familywise_lower_bound'), 'confirmed': final.get('confirmed_improvement')} if final else None})
    log = [line for line in (log_line(row) for row in tail(folder / 'metrics.jsonl') if row.get('kind') in LOG_KINDS) if line][-200:]
    leader_dir = folder / 'leader'
    leader = None
    if manifest.get('leader'):
        report = load(leader_dir / 'report.json')
        leader = {'assigned': 'leader' in ids, 'submitted': (leader_dir / 'submitted-prompts.json').exists(),
                  'nudges': arena.get('nudges', [])[-50:], 'reports': arena.get('leader_reports', []) + ([report] if report else [])}
    duration = (request.get('encounter') or {}).get('duration')
    return {
        'id': folder.name, 'build': manifest.get('build'), 'round': manifest.get('chain_round'),
        'class': str(player.get('class', '')).removeprefix('Class'), 'race': str(player.get('race', '')).removeprefix('Race'),
        'duration': duration, 'fights': manifest.get('fights'), 'confirm_fights': manifest.get('confirm_fights'),
        'model': manifest.get('model'), 'reasoning': manifest.get('reasoning'), 'upstream': (manifest.get('upstream_commit') or '')[:10],
        'baseline_dps': board.get('baseline_dps'), 'state': status.get('state', 'Unknown'), 'status_phase': status.get('phase', ''),
        'live': live, 'phase': board.get('phase') or ('preparing' if not board else 'raid'),
        'prompt_source': manifest.get('prompt_source'), 'tasks_ready': manifest.get('tasks_ready', True),
        'agents': agents, 'history': board.get('history', []), 'leader': leader, 'log': log,
        'finalists': board.get('finalists') or [], 'eliminations': arena.get('eliminations', []),
        'finalist_count': board.get('finalist_count') or manifest.get('finalist_count') or 2, 'agent_count': len(manifest.get('agents') or []),
        'result': ({'winner': summary.get('winner') and {k: summary['winner'].get(k) for k in
                                                       ('agent', 'paired_gain', 'paired_standard_error', 'familywise_lower_bound', 'mean_dps')},
                    'baseline_holdout': (summary.get('baseline') or {}).get('mean_dps'), 'complete': summary.get('complete'),
                    'stop_reason': summary.get('stop_reason')} if summary else None),
        'bounds': describe(rules['identity'], rules.get('tree_names') or []) if rules.get('identity') else None,
        'goal': manifest.get('goal') or '', 'focus': manifest.get('focus') or '',
        'has_ledger': (folder / 'LEDGER.md').is_file(), 'parent': manifest.get('parent_run') and Path(manifest['parent_run']).name}


def agent_view(folder, agent):
    manifest = load(folder / 'manifest.json', {})
    if agent not in (manifest.get('agents') or []):
        return None
    board = load(folder / 'leaderboard.json', {}) or {}
    arena = load(folder / 'arena.json', {}) or {}
    theories = load(folder / 'theories.json', {}) or {}
    workspace = folder / 'agents' / agent
    task = workspace / 'task.txt'
    # The drawer lists an agent's latest parses; one agent scored 1,800 builds, and describing every one took seconds.
    rows = list((board.get('submissions') or {}).get(agent, {}).values())
    total, rows = len(rows), rows[-AGENT_SCORES:]
    scores = [{'id': row['candidate_id'], 'dps': row.get('mean_dps'), 'gain': row.get('paired_gain'),
               'se': row.get('paired_standard_error'), 'note': row.get('rationale', ''), 'phase': row.get('phase', 'raid'),
               'eligible': row.get('promotion_eligible', True), 'review': row.get('promotion_note', ''),
               'changes': summarize(changes_of(folder, row), limit=6), 'brief': brief(changes_of(folder, row), 8),
            'theme': theme_of(folder, row)}
              for row in rows]
    sudden = workspace / 'sudden-death.txt'
    follower = ACTIVITY.get(folder, agent, time.monotonic())
    return {'agent': agent, 'task': task.read_text() if task.exists() else '',
            'activity': follower.summary(recent=activity.RECENT_CALLS, text=4000) if follower else None,
            'rejections': EVALUATOR_FLAGS.get(folder).get(agent, [])[-40:],
            'theories': [row for row in theories.get('history', []) if row.get('agent') == agent],
            'scores': scores[::-1], 'scores_total': total, 'messages': [row for row in arena.get('nudges', []) if row.get('agent') == agent],
            'sudden_death': sudden.read_text() if sudden.exists() else ''}


def suite_view(folder, available):
    manifest = load(folder / 'manifest.json', {})
    state = load(folder / 'suite-state.json', {}) or {}
    status, live = run_state(folder)
    builds = []
    for key, item in (state.get('builds') or {}).items():
        child = available.get(item.get('run') or '')
        row = {'key': key, 'state': item.get('state'), 'round': item.get('round'), 'run': item.get('run'),
               'class': item.get('class'), 'baseline_dps': item.get('baseline_dps')}
        if child is not None:
            board = load(child / 'leaderboard.json', {}) or {}
            summary = load(child / 'summary.json', {}) or {}
            best = [row.get('paired_gain', 0) for row in (board.get('best') or {}).values()]
            row.update(phase=board.get('phase'), agents=len(board.get('agent_states') or {}),
                       searching=sum(s in ('Starting', 'Working') for s in (board.get('agent_states') or {}).values()),
                       best_gain=max(best) if best else None,
                       confirmed=(summary.get('winner') or {}).get('paired_gain') if summary else None)
        builds.append(row)
    paused = (folder / PAUSE_FILE).exists()
    rounds = state.get('rounds_running') or []
    return {'id': folder.name, 'live': live, 'state': status.get('state'), 'builds': builds,
            'agents_per_build': manifest.get('agents_per_build'), 'parallel_builds': manifest.get('parallel_builds'),
            'pause': {'requested': paused, 'state': ('Pausing' if rounds else 'Paused') if paused else 'Running',
                      'available': bool(manifest.get('pause_control')) and live}}


def study(root, exclude=()):
    """The factorial prompt experiment: what each instruction changed in what agents found."""
    rows = prompt_styles.read_history(PROMPT_HISTORY)
    notes = {}
    for run in {row.get('run') for row in rows if row.get('prompt_mode') == 'factorial'}:
        if run and (root / run / 'goal-correction.json').is_file():
            notes[run] = ['goal corrected mid-round: every agent was told to aim for the highest DPS']
    return prompt_experiment.study(rows, exclude=set(exclude), notes=notes)


def make_handler(root):
    class Handler(BaseHTTPRequestHandler):
        def send(self, status, content, content_type='application/json'):
            if not isinstance(content, bytes):
                content = json.dumps(content, allow_nan=False, default=str).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path in STATIC:
                filename, content_type = STATIC[parsed.path]
                return self.send(200, (ASSETS / filename).read_bytes(), content_type)
            query = {key: values[0] for key, values in parse_qs(parsed.query).items()}
            available = runs(root)
            folder = available.get(query.get('id', ''))
            if parsed.path == '/api/runs':
                return self.send(200, {'runs': run_list(available)})
            if parsed.path == '/api/study':
                return self.send(200, study(root, [run for run in query.get('exclude', '').split(',') if run]))
            if folder is None:
                return self.send(404, b'No such run', 'text/plain')
            if parsed.path == '/api/run':
                return self.send(200, run_view(folder))
            if parsed.path == '/api/suite':
                return self.send(200, suite_view(folder, available))
            if parsed.path == '/api/agent':
                view = agent_view(folder, query.get('agent', ''))
                return self.send(200, view) if view else self.send(404, b'No such agent', 'text/plain')
            if parsed.path == '/api/transcript':
                agent = query.get('agent', '')
                path = transcripts.find(folder, agent) if agent in (load(folder / 'manifest.json', {}).get('agents') or []) else None
                if path is None:
                    return self.send(404, b'No conversation found for this agent', 'text/plain')
                text, _ = transcripts.render(path)
                # The newest part matters most; very long conversations are cut from the start.
                limit = 600_000
                if len(text) > limit:
                    text = f'… ({len(text) - limit:,} earlier characters not shown)\n\n' + text[-limit:]
                return self.send(200, text.encode(), 'text/plain; charset=utf-8')
            if parsed.path == '/api/ledger':
                path = folder / 'LEDGER.md'
                return self.send(200, path.read_bytes()[:1024 * 1024] if path.is_file() else b'', 'text/plain; charset=utf-8')
            if parsed.path == '/api/changes' and re.fullmatch(r'[a-f0-9]{64}', query.get('candidate', '')):
                changes = load(folder / 'evaluations' / query['candidate'] / 'changes.json')
                return self.send(200, changes) if changes is not None else self.send(404, b'Not found', 'text/plain')
            return self.send(404, b'Not found', 'text/plain')

        def do_POST(self):
            # Browsers send Origin with cross-site POSTs and a rebinding hostname changes Host; requiring both to
            # name this server keeps other pages from pausing a suite.
            port = self.server.server_address[1]
            host = self.headers.get('Host', '')
            if (urlparse(self.path).path != '/api/pause' or host not in (f'127.0.0.1:{port}', f'localhost:{port}')
                    or self.headers.get('Origin') != f'http://{host}'):
                return self.send(403, b'Forbidden', 'text/plain')
            try:
                body = json.loads(self.rfile.read(min(1024, int(self.headers.get('Content-Length', '0')))))
                name, paused = body['id'], body['paused']
                if not isinstance(paused, bool):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self.send(400, b'Expected {"id": SUITE, "paused": true|false}', 'text/plain')
            folder = runs(root).get(name)
            if folder is None or (load(folder / 'manifest.json', {}) or {}).get('format') != SUITE_FORMAT:
                return self.send(404, b'No such suite', 'text/plain')
            if paused:
                atomic_json(folder / PAUSE_FILE, {'requested_at': utc_now(), 'source': 'dashboard'})
            else:
                (folder / PAUSE_FILE).unlink(missing_ok=True)
            return self.send(200, suite_view(folder, runs(root))['pause'])

        def log_message(self, format, *args):
            if len(args) < 2 or str(args[1]) not in ('200', '304'):
                super().log_message(format, *args)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, default=RUNS)
    parser.add_argument('--port', type=int, default=8767)
    args = parser.parse_args()
    args.runs.mkdir(parents=True, exist_ok=True)
    root = args.runs.resolve()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(root))
    print(f'Arena dashboard: http://127.0.0.1:{args.port}/ — reading {root}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
