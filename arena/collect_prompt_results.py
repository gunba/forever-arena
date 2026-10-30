#!/usr/bin/env python3
"""Collect per-agent prompt exposures and search/holdout outcomes for a DPS suite.

Each agent's outcome is its raid-phase best checked on independent fights, so agents are compared before sudden
death lets the finalists share their work. Runs from before the raid rules have no raid checks and use their
finalist confirmations and elimination order instead.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import statistics

from arena import promotion_note
from build_identity import validate_actions
import prompt_styles
import theme

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = Path(os.environ.get('FOREVER_ARENA_PROMPT_HISTORY') or ROOT / 'docs/prompt-results.jsonl')


def load(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def inferred_angle(prompt):
    text = prompt.lower()
    if any(x in text for x in ('whole fight', 'full-fight', 'entire encounter', 'opening, sustained', 'combining talent and rotation')):
        return 'whole_fight'
    if any(x in text for x in ('resource', 'pooling', 'spending', 'reserves')):
        return 'resources'
    if any(x in text for x in ('proc', 'temporary effects', 'cooldown timing', 'refresh and cooldown')):
        return 'proc_timing'
    if any(x in text for x in ('talent allocation', 'overlooked talents', 'talent pairing', 'talent tree')):
        return 'talents'
    if any(x in text for x in ('rotation', 'ability priority', 'sequence of abilities')):
        return 'rotation'
    return 'unclassified'


def associated_runs(suite):
    root = suite.parent.resolve()
    refs = load(suite / 'references.json', {})
    extras = load(suite / 'prompt-extra-runs.json', [])
    pending = list(root.glob(suite.name + '--*')) + [Path(value) for value in refs.values()] + [Path(value) for value in extras]
    found = {}
    while pending:
        path = pending.pop().resolve()
        if path.parent != root or path in found:
            continue
        manifest = load(path / 'manifest.json', {})
        if not manifest or not isinstance(manifest.get('agents'), list):
            continue
        found[path] = manifest
        if manifest.get('parent_run'):
            pending.append(Path(manifest['parent_run']))
    return sorted(found.items(), key=lambda item: str(item[0]))


def candidate_note(path, identity):
    if not identity:
        return ''
    folder=path / 'evaluations' / identity
    candidate = load(folder / 'candidate.json', {})
    if not candidate:
        return 'Candidate file unavailable for review.'
    note=promotion_note(candidate)
    evidence=folder / 'smoke-prepull-violation.txt'
    if not note and evidence.exists():
        note=evidence.read_text().strip()
    identity=load(path/'rules.json',{}).get('identity')
    result=load(folder/'search-result.json',{})
    if not note and identity and result:
        try:validate_actions(identity,result)
        except ValueError as exc:note=str(exc)
    return note


def has_performance_followup(text):
    return bool(re.search(r'(?<![\w/])[-+]?\d[\d,]*(?:\.\d+)?\s*(?:dps\b|%)',text,re.IGNORECASE))


def rows_for_run(suite, path, manifest):
    board = load(path / 'leaderboard.json', {})
    summary = load(path / 'summary.json', {})
    baseline_candidate=load(path / 'baseline-candidate.json', {})
    baseline_review=promotion_note(baseline_candidate) if baseline_candidate else ''
    baseline = load(path / 'baseline-search.json', {}).get('mean_dps')
    rules = load(path / 'rules.json', {}) or {}
    duration = rules.get('duration_seconds')
    kinds = theme.item_kinds(load(path / 'catalog.json', {}) or {})
    status = load(path / 'status.json', {}).get('state', 'Unknown')
    assignments = {x.get('workspace') for x in load(path / 'subagents.json', []) if x.get('status') == 'fulfilled'}
    prompts = manifest.get('prompt_variations') or []
    arena = load(path / 'arena.json', {}) or {}
    raid_rules = 'raid_checks' in summary
    elimination = arena.get('elimination') or {}
    eliminated = {} if raid_rules else {row.get('agent'): order for order, row in enumerate(elimination.get('eliminated', []), 1)}
    finalists = set(summary.get('finalists') or arena.get('finalists') or [])
    metadata = manifest.get('prompt_metadata') or []
    styles_sent = manifest.get('prompt_steering_styles') or {}
    records = []
    for i, agent in enumerate(manifest['agents']):
        best_row = (board.get('raid_best') or {}).get(agent) or (board.get('best') or {}).get(agent) or {}
        row = {'state': (board.get('agent_states') or {}).get(agent, 'Unknown'),
               'evaluations': len((board.get('submissions') or {}).get(agent, {})),
               'best_dps': best_row.get('mean_dps'), 'gain': best_row.get('paired_gain')}
        prompt = prompts[i] if i < len(prompts) else ''
        meta = metadata[i] if i < len(metadata) and isinstance(metadata[i], dict) else {}
        exact = meta.get('prompt_sha256') == hashlib.sha256(prompt.encode()).hexdigest()
        angle = meta.get('angle') if exact else inferred_angle(prompt)
        match = re.search(r'\(\+(\d+(?:\.\d+)?)%\)', prompt)
        target = meta.get('claimed_target_pct') if exact else float(match.group(1)) if match else None
        search_best = (summary.get('raid_best') or summary.get('search_best') or {}).get(agent) or {}
        best_id = search_best.get('candidate_id') or best_row.get('candidate_id')
        confirmation = ((summary.get('raid_checks') if raid_rules else summary.get('confirmed')) or {}).get(agent) or {}
        final = (summary.get('confirmed') or {}).get(agent) or {}
        confirmed_id = confirmation.get('candidate_id')
        winner = summary.get('winner') or {}
        holdout_base = (summary.get('baseline') or {}).get('mean_dps')
        risk = ('Starting build requires review: '+baseline_review) if baseline_review else (
            candidate_note(path, confirmed_id) if confirmed_id else candidate_note(path, best_id))
        holdout_gain = confirmation.get('paired_gain')
        reviewed_search=bool(summary.get('theme_review') and search_best)
        search_gain = search_best.get('paired_gain') if reviewed_search else row.get('gain')
        best_search_dps = search_best.get('mean_dps') if reviewed_search else row.get('best_dps')
        steering = (manifest.get('prompt_steering') or {}).get(agent, [])
        # How far the agent's raid best moved from the build's theme.
        drift = None
        if best_row.get('candidate_file') and Path(best_row['candidate_file']).exists() and baseline_candidate:
            drift = theme.compare(baseline_candidate, load(Path(best_row['candidate_file']), {}), rules.get('identity'),
                                  rules.get('tree_names') or [], kinds, {})
        records.append({
            'suite': suite.name, 'run': path.name, 'build': manifest.get('build'), 'round': manifest.get('chain_round'),
            'agent': agent, 'model': manifest.get('model'), 'reasoning': manifest.get('reasoning'),
            'duration_seconds': duration, 'search_fights': manifest.get('fights'), 'confirmation_fights': manifest.get('confirm_fights'),
            'gear_locked': manifest.get('gear_locked'), 'prompt_mode': manifest.get('prompt_mode'), 'prompt': prompt,
            'angle': angle or 'unclassified', 'angle_source': 'recorded' if exact else 'inferred', 'claimed_target_pct': target,
            'factors': meta.get('factors') if exact else None,
            'style': (meta.get('style') if exact else None) or prompt_styles.style_of({'prompt': prompt, 'build': manifest.get('build')}),
            'prompt_source': manifest.get('prompt_source') or ('catalog' if manifest.get('prompt_mode') == 'competitive_claims' else manifest.get('prompt_mode')),
            'eliminated_order': eliminated.get(agent), 'raid_rules': raid_rules,
            'finalist': agent in finalists, 'final_holdout_gain_dps': final.get('paired_gain') if raid_rules else None,
            'followup_styles': styles_sent.get(agent, []),
            'theme_level': drift and drift['level'], 'theme_points_moved': drift and drift['moved'],
            'theme_weapons': drift and drift['weapons'],
            'followups': steering, 'task_guidance': (manifest.get('task_guidance') or {}).get(agent, ''),
            'observed_collaboration': (manifest.get('observed_collaboration') or {}).get(agent, []),
            'has_strategy_followup': any(has_performance_followup(s) for s in steering),
            'assigned': agent in assignments, 'state': row.get('state', 'Unknown'), 'run_state': status,
            'evaluations': row.get('evaluations', 0), 'search_baseline_dps': baseline,
            'best_search_dps': best_search_dps, 'search_gain_dps': search_gain,
            'search_gain_pct': 100 * search_gain / baseline if isinstance(search_gain, (int, float)) and baseline else None,
            'best_candidate_id': best_id, 'confirmation_candidate_id': confirmed_id,
            'holdout_baseline_dps': holdout_base, 'holdout_gain_dps': holdout_gain,
            'holdout_gain_pct': 100 * holdout_gain / holdout_base if isinstance(holdout_gain, (int, float)) and holdout_base else None,
            'holdout_paired_se': confirmation.get('paired_standard_error'),
            'holdout_lower_bound': confirmation.get('familywise_lower_bound'),
            'holdout_upper_bound': confirmation.get('familywise_upper_bound'),
            'confirmed_improvement': confirmation.get('confirmed_improvement') if not raid_rules else final.get('confirmed_improvement'),
            'selected_winner': bool(confirmed_id and winner.get('agent') == agent and winner.get('candidate_id') == confirmed_id),
            'promotion_review': risk, 'searches_finished': summary.get('searches_finished'),
            'parent_run': manifest.get('parent_run'),
        })
    # Each agent's independent gain as a share of the run's best agent's, so runs whose starting builds leave more or
    # less to find compare on one scale. Undefined when no agent of the run gained.
    gains = [row['holdout_gain_dps'] for row in records if isinstance(row['holdout_gain_dps'], (int, float))]
    best = max(gains, default=None)
    for row in records:
        gain = row['holdout_gain_dps']
        row['holdout_share_of_best'] = gain / best if isinstance(gain, (int, float)) and best and best > 0 else None
    return records


def aggregate(records, field):
    groups = {}
    for row in records:
        if not row['assigned'] and row['state'] in ('Starting', 'Queued', 'Unknown'):
            continue
        key = row.get(field)
        if field == 'claimed_target_pct' and isinstance(key, (int, float)):
            key = format(key, 'g')
        else:
            key = str(key) if key is not None else 'unclassified'
        group = groups.setdefault(key, {'group': key, 'started': 0, 'finished': 0, 'confirmed': 0,
                                        'confirmed_improvements': 0, 'selected_winners': 0, 'flagged_for_review': 0,
                                        'inferred_labels': 0, 'with_strategy_followup': 0,
                                        'with_observed_collaboration': 0, '_search': [], '_holdout': []})
        group['started'] += 1
        # Under the raid rules eliminated agents finished too; they placed outside the finalists.
        done = row['state'] in ('Finished', 'Eliminated') if row.get('raid_rules') else row['state'] == 'Finished'
        group['inferred_labels'] += field == 'angle' and row['angle_source'] == 'inferred'
        group['finished'] += done
        group['with_strategy_followup'] += row['has_strategy_followup']
        group['with_observed_collaboration'] += bool(row.get('observed_collaboration'))
        if row['promotion_review']:
            group['flagged_for_review'] += 1
        elif done and row['holdout_gain_pct'] is not None:
            group['confirmed'] += 1
            group['confirmed_improvements'] += row['confirmed_improvement'] is True
            group['selected_winners'] += row['selected_winner']
            group['_holdout'].append(row['holdout_gain_pct'])
        if done and row['search_gain_pct'] is not None and not row['promotion_review']:
            group['_search'].append(row['search_gain_pct'])
    for group in groups.values():
        search, holdout = group.pop('_search'), group.pop('_holdout')
        group['mean_search_gain_pct'] = statistics.mean(search) if search else None
        group['mean_holdout_gain_pct'] = statistics.mean(holdout) if holdout else None
    return sorted(groups.values(), key=lambda x: x['group'])


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(text)
    os.replace(temporary, path)


def collect(suite, output=DEFAULT_OUTPUT):
    """Add the outcomes of a suite's rounds, or of one standalone round, to the prompt history."""
    suite = suite.resolve()
    manifest = load(suite / 'manifest.json', {})
    if isinstance(manifest.get('agents'), list):
        # A round. A suite's round is recorded under its suite, so the history never holds a round twice.
        owner = suite.parent / suite.name.split('--')[0]
        if '--' in suite.name and (owner / 'manifest.json').exists():
            return collect(owner, output)
        runs = [(suite, manifest)]
    else:
        runs = associated_runs(suite)
    existing = {}
    if output.exists():
        for line in output.read_text().splitlines():
            row = json.loads(line)
            existing[(row['suite'], row['run'], row['agent'])] = row
    rows = [row for path, manifest in runs for row in rows_for_run(suite, path, manifest)]
    for row in rows:
        existing[(row['suite'], row['run'], row['agent'])] = row
    atomic(output, ''.join(json.dumps(row, ensure_ascii=False) + '\n' for _, row in sorted(existing.items())))
    relevant = [row for row in existing.values() if row['suite'] == suite.name]
    atomic(suite / 'prompt-results.jsonl', ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in relevant))
    targets=aggregate(relevant, 'claimed_target_pct')
    targets.sort(key=lambda item: float(item['group']) if item['group'] != 'unclassified' else float('inf'))
    analysis = {'updated_records': len(relevant), 'by_angle': aggregate(relevant, 'angle'),
                'by_claimed_target_pct': targets, 'by_style': aggregate(relevant, 'style'),
                'style_ranking': prompt_styles.summary(list(existing.values())),
                'note': 'Descriptive only: builds, baselines, prompts, follow-ups and search effort differ; this is not a controlled causal comparison. Style ranks compare agents within the same run by independently checked gain and steer which prompts new runs use.'}
    atomic(suite / 'prompt-analysis.json', json.dumps(analysis, indent=2) + '\n')
    return {'records': len(relevant), 'finished': sum(r['state'] in ('Finished', 'Eliminated') for r in relevant),
            'with_confirmation': sum(r['holdout_gain_pct'] is not None for r in relevant)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    print(json.dumps(collect(args.suite, args.output)), flush=True)


if __name__ == '__main__':
    main()
