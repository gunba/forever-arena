#!/usr/bin/env python3
"""Serve the simulator arena's run records and hardware samples; read-only apart from the suite pause control."""
import argparse
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse, unquote
import mimetypes
import re
from dashboard_resources import ResourceSampler

from run_record import atomic_json, observed_status, utc_now

ASSETS = Path(__file__).with_name('dashboard')
DOWNLOADS = {'manifest.json', 'metrics.jsonl', 'log.jsonl', 'summary.json', 'status.json', 'display.json',
             'leaderboard.json', 'theories.json', 'ledger.jsonl', 'LEDGER.md', 'winner-candidate.json',
             'winner-request.json', 'resources.jsonl', 'prompt-results.jsonl', 'prompt-analysis.json'}
STATIC = {'/': ('index.html', 'text/html; charset=utf-8'),
          '/app.css': ('app.css', 'text/css; charset=utf-8'),
          '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
          '/resources.js': ('resources.js', 'text/javascript; charset=utf-8'),
          '/scene.js': ('scene.js', 'text/javascript; charset=utf-8')}
RUN_MARKERS = ('metrics.jsonl', 'log.jsonl', 'manifest.json')
# Kept in step with suite.py, whose coordinators hold new builds and rounds while it exists.
PAUSE_FILE = 'pause.json'


def reject_constant(value):
    raise ValueError(f'non-finite JSON number: {value}')


def read_json(path, errors):
    if not path.exists():
        return None
    try:
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('JSON document exceeds 8 MiB')
        return json.loads(path.read_text(), parse_constant=reject_constant)
    except (OSError, ValueError) as error:
        errors.append(f'{path.name}: {error}')
        return None


def metric_tail(path, errors):
    """Return up to 1,000 complete records from the last MiB; writers may still be appending."""
    if not path.exists():
        return []
    try:
        with path.open('rb') as stream:
            size = stream.seek(0, 2)
            start = max(0, size - 1024 * 1024)
            stream.seek(start)
            if start:
                stream.readline()
            lines = stream.read().splitlines(keepends=True)
        rows = []
        for line in lines[-1000:]:
            if not line.endswith(b'\n'):
                continue
            try:
                row = json.loads(line, parse_constant=reject_constant)
                if not isinstance(row, dict):
                    raise ValueError('metric record must be an object')
                rows.append(row)
            except ValueError as error:
                errors.append(f'{path.name}: {error}')
        return rows
    except OSError as error:
        errors.append(f'{path.name}: {error}')
        return []


def run_catalog(available):
    """Summarize navigation without reading metrics."""
    delegated = {}
    for name, path in available.items():
        entries = read_json(path / 'delegations.json', [])
        if not isinstance(entries, dict):continue
        for entry in entries.values():
            owner = entry.get('owner') if isinstance(entry, dict) else None
            if not isinstance(owner, str):continue
            child = Path(owner).name
            if child != name and child in available and Path(owner).resolve() == available[child].resolve():
                delegated[child] = name
    catalog = []
    for name, path in available.items():
        status = read_json(path / 'status.json', [])
        status = (observed_status(status) or {}) if isinstance(status, dict) else {}
        display = read_json(path / 'display.json', [])
        display = display if isinstance(display, dict) else {}
        label = status.get('state', 'Unknown')
        live = label in ('Running', 'Evaluating') and status.get('liveness') == 'alive'
        if label in ('Running', 'Evaluating') and not live:
            label = 'Unverified'
        bucket = ('live' if live else 'finished' if label in ('Complete', 'Completed') else
                  'stopped' if label in ('Failed', 'Interrupted', 'Stopped', 'Cancelled', 'Error') else 'other')
        parent = delegated.get(name)
        try:
            updated = (path / 'status.json').stat().st_mtime if status else path.stat().st_mtime
        except OSError:
            updated = 0
        manifest = read_json(path / 'manifest.json', [])
        try:
            created = datetime.fromisoformat(manifest['created_at']).timestamp()
        except (TypeError, KeyError, ValueError):
            try:
                created = (path / 'manifest.json').stat().st_mtime
            except OSError:
                created = updated
        catalog.append({'id': name, 'title': display.get('title') or name, 'state': label,
                        'phase': status.get('phase', ''), 'live': live, 'bucket': bucket,
                        'format': manifest.get('format') if isinstance(manifest, dict) else None,
                        'parent': parent, 'created': created, 'updated': updated})
    return sorted(catalog, key=lambda row: (not row['live'], row['parent'] is not None, -row['updated'], row['id']))


def select_default_run(catalog):
    """Prefer the master of an active suite, including live delegated shards."""
    suites = {row['id']:row for row in catalog if row['format'] == 'dps-agent-suite-v1'}
    roots = {}
    for row in suites.values():
        if not row['live']:continue
        root = row
        seen = set()
        while root.get('parent') in suites and root['id'] not in seen:
            seen.add(root['id'])
            root = suites[root['parent']]
        roots[root['id']] = root
    candidates = list(roots.values()) or [row for row in catalog if row['live']] or [row for row in catalog if not row['parent']]
    return max(candidates, key=lambda row: (row['created'], row['id']), default=None)


@lru_cache(maxsize=1024)
def _lineage_file(path, modified, size):
    data = read_json(Path(path), [])
    if not isinstance(data, dict):
        return None
    name = Path(path).name
    if name == 'summary.json':
        winner = data.get('winner') or {}
        return {'complete':data.get('complete'), 'plateau':data.get('plateau'),
                'statistical_plateau':data.get('statistical_plateau'), 'stop_reason':data.get('stop_reason'),
                'stop_marker':data.get('stop_marker'), 'baseline':(data.get('baseline') or {}).get('mean_dps'),
                'winner':{key:winner.get(key) for key in ('agent','confirmed_improvement','paired_gain','paired_standard_error')}}
    if name == 'manifest.json':
        return {key:data.get(key) for key in ('parent_run','engine_sha256','baseline_candidate_sha256')}
    if name == 'base-request.json':
        encounter = dict(data.get('encounter') or {})
        if encounter.get('durationVariation') in (None,0):
            encounter.pop('durationVariation',None)
        return encounter
    return None


def _lineage_read(path):
    try:
        stat = path.stat()
        return _lineage_file(str(path),stat.st_mtime_ns,stat.st_size)
    except OSError:
        return None


def lineage_progress(folder, available):
    """Sum promoted paired gains in a contiguous, comparable encounter lineage.

    An encounter or engine change starts a new comparison; a missing or divergent
    parent makes the total unavailable rather than silently reporting a partial sum.
    """
    current = folder
    anchor_encounter = _lineage_read(current/'base-request.json')
    anchor_manifest = _lineage_read(current/'manifest.json')
    if anchor_encounter is None or anchor_manifest is None:
        return None
    engine = anchor_manifest.get('engine_sha256')
    seen = set()
    gains = []
    baseline = None
    origin = None
    child_manifest = None
    earlier_incomparable = False
    while current is not None:
        if current in seen:
            return None
        seen.add(current)
        manifest = _lineage_read(current/'manifest.json')
        encounter = _lineage_read(current/'base-request.json')
        if manifest is None or encounter is None:
            return None
        if encounter != anchor_encounter or manifest.get('engine_sha256') != engine:
            earlier_incomparable = True
            break
        if child_manifest is not None:
            try:
                winner_hash = hashlib.sha256((current/'winner-candidate.json').read_bytes()).hexdigest()
            except OSError:
                return None
            if child_manifest.get('baseline_candidate_sha256') != winner_hash:
                return None
        summary = _lineage_read(current/'summary.json')
        if summary and (summary.get('complete') or child_manifest is not None):
            starting = summary.get('baseline')
            if isinstance(starting,(int,float)) and math.isfinite(starting):
                baseline,origin = starting,current.name
            winner = summary.get('winner') or {}
            gain = winner.get('paired_gain')
            if winner.get('confirmed_improvement') and isinstance(gain,(int,float)) and math.isfinite(gain):
                gains.append(gain)
        parent = manifest.get('parent_run')
        if not parent:
            break
        child_manifest = manifest
        current = available.get(Path(parent).name)
        if current is None:
            return None
    if baseline is None:
        return None
    total = math.fsum(gains)
    return {'gain_dps':total,'baseline_dps':baseline,'gain_pct':100*total/baseline if baseline else None,
            'winning_rounds':len(gains),'origin_run':origin,'duration_seconds':anchor_encounter.get('duration'),
            'earlier_incomparable':earlier_incomparable}


def paired_overall_progress(folder, available, comparison):
    """Use a direct paired comparison only while both recorded endpoints remain current."""
    if not isinstance(comparison,dict):
        return None
    manifest = _lineage_read(folder/'manifest.json')
    encounter = _lineage_read(folder/'base-request.json')
    original_encounter = comparison.get('encounter')
    if manifest is None or encounter is None or not isinstance(original_encounter,dict):
        return None
    expected_encounter = dict(original_encounter)
    if expected_encounter.get('durationVariation') in (None,0):
        expected_encounter.pop('durationVariation',None)
    engine = comparison.get('engine_sha256')
    if encounter != expected_encounter or not engine or manifest.get('engine_sha256') != engine:
        return None
    summary = _lineage_read(folder/'summary.json') or {}
    if summary.get('complete') and (summary.get('winner') or {}).get('confirmed_improvement'):
        try:
            current_hash = hashlib.sha256((folder/'winner-candidate.json').read_bytes()).hexdigest()
        except OSError:
            return None
    else:
        try:
            current_hash = hashlib.sha256((folder/'baseline-candidate.json').read_bytes()).hexdigest()
        except OSError:
            return None
        if current_hash != manifest.get('baseline_candidate_sha256'):
            return None
    if current_hash != comparison.get('final_candidate_sha256'):
        return None
    cursor = folder
    seen = set()
    while cursor.name != comparison.get('initial_run'):
        if cursor in seen:
            return None
        seen.add(cursor)
        child_manifest = _lineage_read(cursor/'manifest.json') or {}
        if child_manifest.get('engine_sha256') != engine:
            return None
        cursor = available.get(Path(child_manifest.get('parent_run') or '').name)
        if cursor is None:
            return None
        try:
            parent_hash = hashlib.sha256((cursor/'winner-candidate.json').read_bytes()).hexdigest()
        except OSError:
            return None
        if parent_hash != child_manifest.get('baseline_candidate_sha256'):
            return None
    initial = _lineage_read(cursor/'manifest.json') or {}
    try:
        initial_hash = hashlib.sha256((cursor/'baseline-candidate.json').read_bytes()).hexdigest()
    except OSError:
        return None
    if (initial.get('engine_sha256') != engine or initial.get('baseline_candidate_sha256') != initial_hash or
            initial_hash != comparison.get('initial_candidate_sha256')):
        return None
    baseline,gain,fights = (comparison.get(key) for key in ('baseline_dps','gain_dps','fights'))
    if (not isinstance(baseline,(int,float)) or not math.isfinite(baseline) or baseline <= 0 or
            not isinstance(gain,(int,float)) or not math.isfinite(gain) or
            not isinstance(fights,int) or fights < 2):
        return None
    return {'gain_dps':gain,'baseline_dps':baseline,'gain_pct':100*gain/baseline,'method':'paired',
            'fights':fights,'paired_standard_error':comparison.get('paired_standard_error'),
            'origin_run':cursor.name,'duration_seconds':encounter.get('duration'),'earlier_incomparable':False}


def suite_pause(selected, catalog, available):
    """Return the pause state of the suite behind a run, or None if it has no pause control.

    The pause applies to the master suite, whose delegated shards follow it. It is Pausing until
    every round that a live coordinator started has finished.
    """
    rows = {row['id']: row for row in catalog}
    master, seen = selected, set()
    while rows.get(master, {}).get('parent') in rows and master not in seen:
        seen.add(master)
        master = rows[master]['parent']
    folder = available.get(master)
    manifest = read_json(folder / 'manifest.json', []) if folder else None
    if (not isinstance(manifest, dict) or manifest.get('format') != 'dps-agent-suite-v1'
            or not manifest.get('pause_control')):
        return None
    coordinators = [master] + [row['id'] for row in catalog
                               if row['parent'] == master and row['format'] == 'dps-agent-suite-v1']
    live = [name for name in coordinators if rows[name]['live']]
    running = set()
    for name in live:
        suite = read_json(available[name] / 'suite-state.json', [])
        if isinstance(suite, dict):
            running.update(key for key in suite.get('rounds_running', []) if isinstance(key, str))
    requested = (folder / PAUSE_FILE).exists()
    return {'run': master, 'live': bool(live), 'requested': requested, 'rounds_running': sorted(running),
            'state': ('Pausing' if running else 'Paused') if requested else 'Running'}


def latest_theories(folder, errors):
    """Return each agent's most recent self-reported theory, or an empty mapping."""
    data = read_json(folder / 'theories.json', errors)
    agents = data.get('agents') if isinstance(data, dict) else None
    return {name: entry for name, entry in agents.items() if isinstance(entry, dict)} if isinstance(agents, dict) else {}


SCENE_EVENTS = ('candidate_result', 'agent_theory', 'leader_nudge', 'agent_eliminated', 'leader_report',
                'search_status', 'confirmation_result', 'agent_report')


def scene_events(folder, errors, limit=60):
    """Return the latest arena events in compact form for the scene and its combat log."""
    events = []
    for row in metric_tail(folder / 'metrics.jsonl', errors):
        kind = row.get('kind')
        if kind not in SCENE_EVENTS:
            continue
        event = {'kind': kind, 'at': row.get('recorded_at'), 'agent': row.get('agent')}
        if kind == 'candidate_result':
            event.update(dps=row.get('mean_dps'), gain=row.get('paired_gain'), se=row.get('paired_standard_error'),
                         eligible=row.get('promotion_eligible', True), best=row.get('best_dps'), id=(row.get('candidate_id') or '')[:12])
        elif kind == 'agent_theory':
            event['text'] = row.get('theory')
        elif kind in ('leader_nudge', 'leader_report', 'agent_report'):
            event['text'] = row.get('message')
        elif kind == 'agent_eliminated':
            event.update(dps=row.get('best_dps'), gain=row.get('gain'), survivors=row.get('survivors'))
        elif kind == 'search_status':
            if row.get('state') not in ('Finished', 'Failed', 'Timed out'):
                continue
            event['state'] = row.get('state')
        elif kind == 'confirmation_result':
            event.update(gain=row.get('paired_gain'), se=row.get('paired_standard_error'),
                         confirmed=row.get('confirmed_improvement'), fights=row.get('fights'))
        events.append(event)
    return events[-limit:]


def agent_rows(child, manifest, display, assigned, errors):
    """Return each agent's progress row with its prompt, follow-ups, theory and best candidate."""
    tables = {table.get('title', ''): table.get('rows', []) for table in display.get('tables', [])}
    progress = tables.get('Search progress · best scores are exploratory', [])
    proposals = tables.get('Candidates and changes · search bank', [])
    prompts = dict(zip(manifest.get('agents', []), manifest.get('prompt_variations', [])))
    metadata = dict(zip(manifest.get('agents', []), manifest.get('prompt_metadata') or []))
    theories = latest_theories(child, errors)
    rows = []
    for entry in progress:
        agent = dict(entry)
        name = agent.get('search')
        if agent.get('state') == 'Starting':
            agent['state'] = 'Launched' if name in assigned else 'Queued'
        agent['prompt'] = prompts.get(name, '')
        agent['style'] = (metadata.get(name) or {}).get('style')
        agent['guidance'] = (manifest.get('task_guidance') or {}).get(name, '')
        agent['steering'] = (manifest.get('prompt_steering') or {}).get(name, [])
        agent['collaboration'] = (manifest.get('observed_collaboration') or {}).get(name, [])
        agent['theory'] = theories.get(name)
        matches = [candidate for candidate in proposals if candidate.get('search') == name and
                   candidate.get('dps') == agent.get('best_dps') and
                   candidate.get('eligibility', 'Eligible') == 'Eligible']
        agent['best_candidate'] = matches[-1] if matches else None
        rows.append(agent)
    return rows


def leader_state(child, manifest, assigned, errors):
    if not manifest.get('leader'):
        return None
    return {'assigned': 'leader' in assigned, 'prompts_submitted': (child / 'leader' / 'submitted-prompts.json').exists(),
            'source': manifest.get('prompt_source'), 'tasks_ready': manifest.get('tasks_ready', True)}


def scene(child, manifest, display, assigned, errors, live):
    """Everything the arena scene needs for one run."""
    request = read_json(child / 'base-request.json', errors) or {}
    try:
        player = request['raid']['parties'][0]['players'][0]
        class_name, race = str(player.get('class', '')).removeprefix('Class'), str(player.get('race', '')).removeprefix('Race')
    except (KeyError, IndexError, TypeError):
        class_name, race = '', ''
    summary = _lineage_read(child / 'summary.json') or {}
    return {'run': child.name, 'build': manifest.get('build'), 'class': class_name, 'race': race,
            'round': manifest.get('chain_round'), 'baseline_dps': (read_json(child / 'baseline-search.json', errors) or {}).get('mean_dps'),
            'agents': agent_rows(child, manifest, display, assigned, errors),
            'arena': read_json(child / 'arena.json', errors) or {}, 'leader': leader_state(child, manifest, assigned, errors),
            'events': scene_events(child, errors) if live else [], 'live': live,
            'winner': (summary.get('winner') or {}) if summary.get('complete') else None}


def suite_build_group(build):
    """Classify a build by its current suite and child-run state."""
    if build.get('active'):return 'active'
    state=build.get('state','');run_state=build.get('run_state','')
    if state=='Not selected':return 'not_selected'
    if build.get('stop_reason')=='no_confirmed_improvement':return 'completed'
    if state in ('Failed','Incomplete','Interrupted','Review required','Timed out') or run_state in ('Failed','Incomplete','Interrupted','Error','Review required','Timed out'):
        return 'attention'
    if state=='Stopped · small gains' or build.get('plateau') is True:return 'completed'
    return 'waiting'


def suite_overview(folder, available, errors):
    """Return compact, current per-build summaries for a DPS suite."""
    suite = read_json(folder / 'suite-state.json', errors) or {}
    references = read_json(folder / 'references.json', errors) or {}
    for path in sorted((folder / 'reference-shards').glob('*.json')):
        references.update(read_json(path, errors) or {})
    result = []
    for key, item in (suite.get('builds') or {}).items():
        row = dict(item)
        run = Path(references[key]).name if key in references else item.get('run')
        row['run'] = run
        child = available.get(run)
        row.update(active=False, agents=[], reports=[], recent=[])
        if child is not None:
            lineage_child = child
            marker = _lineage_read(child / 'summary.json') or {}
            if marker.get('stop_marker'):
                row['stop_reason'] = marker.get('stop_reason')
                source = available.get(Path((_lineage_read(child / 'manifest.json') or {}).get('parent_run') or '').name)
                if source is not None:
                    child = source
                    row['run'] = source.name
                    row['round'] = (read_json(source/'manifest.json', errors) or {}).get('chain_round') or row.get('round')
            row['cumulative'] = lineage_progress(lineage_child,available)
            if re.fullmatch(r'[A-Za-z0-9_]+',key):
                comparison = read_json(folder/'net-comparisons'/f'{key}.json',errors)
                paired = paired_overall_progress(lineage_child,available,comparison)
                if paired is not None:
                    row['cumulative'] = paired
            display = read_json(child / 'display.json', errors) or {}
            manifest = read_json(child / 'manifest.json', errors) or {}
            status = observed_status(read_json(child / 'status.json', errors)) or {}
            current = _lineage_read(child / 'summary.json') or {}
            row['stop_reason'] = row.get('stop_reason') or current.get('stop_reason')
            statistical = current.get('statistical_plateau')
            row['plateau'] = current.get('complete') is True and (statistical if statistical is not None else current.get('plateau')) is True
            if key in references:
                baseline = read_json(child / 'baseline-search.json', errors) or {}
                row['baseline_dps'] = baseline.get('mean_dps', row.get('baseline_dps'))
                row['round'] = manifest.get('chain_round') or row.get('round')
                if current.get('complete'):
                    winner = current.get('winner') or {}
                    row['gain_dps'] = winner.get('paired_gain') if winner.get('confirmed_improvement') else 0
                else:
                    parent = available.get(Path(manifest.get('parent_run') or '').name)
                    if parent is not None:
                        previous = _lineage_read(parent / 'summary.json') or {}
                        winner = previous.get('winner') or {}
                        if winner.get('confirmed_improvement'):
                            row['gain_dps'] = winner.get('paired_gain', row.get('gain_dps'))
            assignments = read_json(child / 'subagents.json', errors) or []
            assigned = {entry.get('workspace') for entry in assignments if entry.get('status') == 'fulfilled'}
            tables = {table.get('title', ''): table.get('rows', []) for table in display.get('tables', [])}
            proposals = tables.get('Candidates and changes · search bank', [])
            row['reports'] = tables.get('APL modeling reports', [])[-10:]
            row['recent'] = proposals[-15:][::-1]
            live = status.get('state') in ('Running', 'Evaluating') and status.get('liveness') == 'alive'
            row['scene'] = scene(child, manifest, display, assigned, errors, live)
            row['agents'] = row['scene']['agents']
            leader = row['scene']['leader'] or {}
            row['active'] = live and (status.get('state') == 'Evaluating' or
                any(a.get('state') in ('Working', 'Launched') for a in row['agents']) or
                (leader.get('assigned') and not leader.get('tasks_ready')))
            if not row['active']:
                row['scene']['events'] = []
            row['run_state'] = status.get('state', '')
        row['group'] = suite_build_group(row)
        result.append(row)
    return {'builds': result, 'reports': suite.get('reports', [])[-20:],
            'stop_policy': read_json(folder / 'stop-policy.json', errors) or {},
            'prompt_analysis': read_json(folder / 'prompt-analysis.json', errors) or {},
            'prompt_tracking': read_json(folder / 'prompt-tracker-status.json', errors) or {}}


def make_handler(root):
    game_assets = Path(__file__).resolve().parents[2] / 'assets' / 'img'

    def runs():
        found = {}
        if any((root / name).exists() for name in RUN_MARKERS):
            found['.'] = root
        for child in sorted(root.iterdir()):
            if child.is_dir() and not child.is_symlink() and any((child / name).exists() for name in RUN_MARKERS):
                found[child.name] = child
        return found

    sampler = ResourceSampler(runs)

    class Handler(BaseHTTPRequestHandler):
        resources = sampler

        def send(self, status, content, content_type, download=None):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            if download:
                self.send_header('Content-Disposition', f'attachment; filename="{download}"')
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path in STATIC:
                filename, content_type = STATIC[parsed.path]
                return self.send(200, (ASSETS / filename).read_bytes(), content_type)
            if parsed.path.startswith('/game/'):
                path = (game_assets / unquote(parsed.path.removeprefix('/game/'))).resolve()
                if (path.is_relative_to(game_assets) and path.is_file() and
                        path.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp', '.svg', '.avif'} and
                        path.stat().st_size <= 4 * 1024**2):
                    content = path.read_bytes()
                    mime = 'image/avif' if b'ftypavif' in content[:32] else mimetypes.guess_type(str(path))[0]
                    return self.send(200, content, mime or 'application/octet-stream')
                return self.send(404, b'Not found', 'text/plain')
            available = runs()
            query = parse_qs(parsed.query)
            selected = query.get('run', [''])[0]
            if parsed.path == '/api/candidate-diff' and selected in available:
                identity = query.get('id', [''])[0]
                if not re.fullmatch(r'[a-f0-9]{64}', identity):
                    return self.send(400, b'Invalid candidate ID', 'text/plain')
                folder = available[selected].resolve()
                path = (folder / 'evaluations' / identity / 'changes.json').resolve()
                if not path.is_relative_to(folder / 'evaluations') or not path.is_file():
                    return self.send(404, b'Not found', 'text/plain')
                errors = []
                changes = read_json(path, errors)
                if errors:
                    return self.send(500, '; '.join(errors).encode(), 'text/plain')
                return self.send(200, json.dumps(changes, allow_nan=False).encode(), 'application/json')
            if parsed.path == '/api/state':
                catalog = run_catalog(available)
                if not selected:
                    preferred = select_default_run(catalog)
                    selected = preferred['id'] if preferred else next(iter(available), '')
                errors = []
                state = {'runs': list(available), 'run_summaries': catalog, 'selected': selected, 'errors': errors, 'metrics': []}
                if selected in available:
                    folder = available[selected]
                    for field, filename in [('manifest', 'manifest.json'), ('summary', 'summary.json'),
                                            ('status', 'status.json'), ('display', 'display.json')]:
                        state[field] = read_json(folder / filename, errors)
                    state['theories'] = latest_theories(folder, errors)
                    manifest = state['manifest'] if isinstance(state['manifest'], dict) else {}
                    if manifest.get('agents') and isinstance(state['display'], dict):
                        assignments = read_json(folder / 'subagents.json', errors) or []
                        assigned = {e.get('workspace') for e in assignments if isinstance(e, dict) and e.get('status') == 'fulfilled'}
                        live = (observed_status(state['status']) or {}).get('liveness') == 'alive'
                        state['scene'] = scene(folder, manifest, state['display'], assigned, errors, True)
                        state['scene']['live'] = live
                    ledger = folder / 'LEDGER.md'
                    try:
                        state['ledger'] = ledger.read_text()[:512 * 1024] if ledger.is_file() else None
                    except OSError as error:
                        errors.append(f'LEDGER.md: {error}')
                    assignment_file = folder / 'subagents.json'
                    if assignment_file.exists():
                        state['agent_assignments'] = read_json(assignment_file, errors)
                    metrics_file = folder / 'metrics.jsonl'
                    if not metrics_file.exists():
                        metrics_file = folder / 'log.jsonl'
                    state['metrics'] = metric_tail(metrics_file, errors)
                    state['metrics_file'] = metrics_file.name
                    state['status'] = observed_status(state.get('status'))
                    if (state.get('manifest') or {}).get('format') == 'dps-agent-suite-v1':
                        state['suite'] = suite_overview(folder, available, errors)
                        state['pause'] = suite_pause(selected, catalog, available)
                    state['downloads'] = [name for name in sorted(DOWNLOADS) if (folder / name).is_file()]
                state['resources'] = sampler.snapshot(selected)
                state['run_names'] = {row['id']: row['title'] for row in catalog}
                return self.send(200, json.dumps(state, allow_nan=False).encode(), 'application/json')
            name = parsed.path.removeprefix('/download/')
            if parsed.path.startswith('/download/') and name in DOWNLOADS and selected in available:
                path = available[selected] / name
                if path.is_file() and not path.is_symlink():
                    if path.stat().st_size > 32 * 1024 * 1024:
                        return self.send(413, b'Download exceeds 32 MiB', 'text/plain')
                    return self.send(200, path.read_bytes(), 'application/octet-stream', name)
            self.send(404, b'Not found', 'text/plain')

        def do_POST(self):
            # Browsers send Origin with cross-site POSTs, and a rebinding hostname changes Host; requiring both to name
            # this server keeps other web pages from pausing a run.
            port = self.server.server_address[1]
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            host = self.headers.get('Host', '')
            if (urlparse(self.path).path != '/api/pause' or host not in hosts
                    or self.headers.get('Origin') != f'http://{host}'
                    or self.headers.get('Content-Type', '').split(';')[0].strip() != 'application/json'):
                return self.send(403, b'Forbidden', 'text/plain')
            try:
                length = int(self.headers.get('Content-Length', ''))
                if not 0 < length <= 1024:
                    raise ValueError('bad length')
                body = json.loads(self.rfile.read(length))
                name, paused = body['run'], body['paused']
                if not isinstance(name, str) or not isinstance(paused, bool):
                    raise ValueError('bad fields')
            except (ValueError, KeyError, TypeError):
                return self.send(400, b'Expected {"run": NAME, "paused": true|false}', 'text/plain')
            available = runs()
            pause = suite_pause(name, run_catalog(available), available) if name in available else None
            if pause is None or pause['run'] != name:
                return self.send(404, b'No suite with a pause control', 'text/plain')
            path = available[name] / PAUSE_FILE
            if paused:
                if not pause['live']:
                    return self.send(409, b'The suite is not running', 'text/plain')
                atomic_json(path, {'requested_at': utc_now(), 'source': 'dashboard'})
            else:
                path.unlink(missing_ok=True)
            pause = suite_pause(name, run_catalog(available), available)
            return self.send(200, json.dumps(pause).encode(), 'application/json')

        def log_message(self, format, *args):
            if len(args) < 2 or str(args[1]) not in ('200', '304'):
                super().log_message(format, *args)

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8767)
    args = parser.parse_args()
    root = args.runs.resolve(strict=True)
    if not root.is_dir():
        parser.error('--runs must be a directory')
    handler = make_handler(root)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler)
    handler.resources.start()
    print(f'Arena dashboard: http://127.0.0.1:{args.port}/ — reading {root}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        handler.resources.close()


if __name__ == '__main__':
    main()
