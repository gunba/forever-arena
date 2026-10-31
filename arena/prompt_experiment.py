"""Summarise the factorial prompt experiment: how each instruction changed what agents found.

    python3 arena/prompt_experiment.py [--history docs/prompt-results.jsonl] [--json]

Every agent of a `--prompt-experiment` run got one level of each factor (prompt_styles.FACTORS). The outcome is
the agent's raid best's gain on independent fights as a share of the best such gain in its run
(`holdout_share_of_best`; the raid checks every agent, finalist or not), so runs whose starting builds leave more or
less to find weigh alike. For each factor the table gives each level's agents, mean share and mean within-run rank,
and the main effects come from one least squares fit of the share on every factor's levels (the control is the
reference) and the claim's signed size.
"""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from prompt_styles import FACTORS, factor_text, read_history

ROOT = Path(__file__).resolve().parents[1]


def ranked(rows):
    """Rows of factorial runs with a share of the run's best gain, and a within-run rank by independent gain."""
    runs = defaultdict(list)
    for row in rows:
        gain, share = row.get('holdout_gain_pct'), row.get('holdout_share_of_best')
        if (row.get('prompt_mode') == 'factorial' and row.get('factors') and isinstance(gain, (int, float))
                and math.isfinite(gain) and isinstance(share, (int, float))):
            runs[row['run']].append(row)
    out = []
    for group in runs.values():
        if len(group) < 3:
            continue
        for row in group:
            beaten = sum(other['holdout_gain_pct'] < row['holdout_gain_pct'] for other in group if other is not row)
            tied = sum(other['holdout_gain_pct'] == row['holdout_gain_pct'] for other in group if other is not row)
            out.append({**row, 'rank': (beaten + tied / 2) / (len(group) - 1)})
    return out


def mean_se(values):
    if not values:
        return None, None
    mean = sum(values) / len(values)
    if len(values) < 2:
        return mean, None
    var = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return mean, math.sqrt(var / len(values))


def solve(a, b):
    """Solve a x = b by Gaussian elimination with partial pivoting; None if singular."""
    n = len(b)
    m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(m[r][col]))
        if abs(m[pivot][col]) < 1e-12:
            return None
        m[col], m[pivot] = m[pivot], m[col]
        for r in range(n):
            if r != col:
                f = m[r][col] / m[col][col]
                m[r] = [x - f * y for x, y in zip(m[r], m[col])]
    return [m[i][n] / m[i][i] for i in range(n)]


def effects(rows):
    """Least squares main effects on the share of the best gain: intercept, one column per non-control level, the
    claim's signed size."""
    names = ['intercept'] + [f'{factor}={level}' for factor, levels in FACTORS for level in levels] + ['claim_pct']

    def features(row):
        f = row['factors']
        x = [1.0] + [1.0 if f.get(factor) == level else 0.0 for factor, levels in FACTORS for level in levels]
        pct = f.get('claim_pct') or 0
        return x + [pct if f.get('claim') == 'better' else -pct if f.get('claim') == 'worse' else 0.0]

    x = [features(row) for row in rows]
    y = [row['holdout_share_of_best'] for row in rows]
    k = len(names)
    if len(rows) <= k:
        return None
    xtx = [[sum(r[i] * r[j] for r in x) for j in range(k)] for i in range(k)]
    xty = [sum(r[i] * v for r, v in zip(x, y)) for i in range(k)]
    beta = solve(xtx, xty)
    if beta is None:
        return None
    residual = [v - sum(b * c for b, c in zip(beta, r)) for r, v in zip(x, y)]
    sigma2 = sum(e * e for e in residual) / (len(rows) - k)
    inverse = [solve(xtx, [1.0 if i == j else 0.0 for i in range(k)]) for j in range(k)]
    return [{'term': name, 'estimate': b, 'se': math.sqrt(max(0.0, sigma2 * inverse[i][i]))}
            for i, (name, b) in enumerate(zip(names, beta))]


def summary(rows):
    rows = ranked(rows)
    table = []
    for factor, levels in FACTORS:
        for level in (*levels, None):
            group = [row for row in rows if row['factors'].get(factor) == level]
            share, share_se = mean_se([row['holdout_share_of_best'] for row in group])
            rank, rank_se = mean_se([row['rank'] for row in group])
            table.append({'factor': factor, 'level': level or 'none', 'agents': len(group), 'share': share,
                          'share_se': share_se, 'rank': rank, 'rank_se': rank_se})
    return {'agents': len(rows), 'runs': len({row['run'] for row in rows}), 'levels': table, 'effects': effects(rows)}


# A run whose best gain on independent fights is under this many times an agent's typical paired standard error left
# little to find: an agent's share then carries a standard error above 1/NOISY_BEST_GAIN_SE from measurement alone.
NOISY_BEST_GAIN_SE = 10


def design():
    """Each factor's levels and the sentence each level adds, worded for a raid of 30 with 5 finalists."""
    rows = []
    for factor, levels in FACTORS:
        for level in (*levels, None):
            text = factor_text({factor: level, 'claim_pct': 'N'} if factor == 'claim' else {factor: level}, 29, 5)
            rows.append({'factor': factor, 'level': level or 'none', 'text': text})
    return rows


def study(history, exclude=(), notes=None):
    """Everything the dashboard's prompt study shows: the design, the runs (each can be left out), the level means,
    the main effects, each level's mean share run by run, and every agent. notes maps a run to remarks about it."""
    every = [row for row in history if row.get('prompt_mode') == 'factorial' and row.get('factors')]
    runs = []
    for run in sorted({row['run'] for row in every}):
        group = [row for row in every if row['run'] == run]
        gains = [row['holdout_gain_pct'] for row in group if isinstance(row.get('holdout_gain_pct'), (int, float))]
        dps = [row['holdout_gain_dps'] for row in group if isinstance(row.get('holdout_gain_dps'), (int, float))]
        best = max(gains) if gains else None
        errors = sorted(row['holdout_paired_se'] for row in group if isinstance(row.get('holdout_paired_se'), (int, float)))
        se = errors[len(errors) // 2] if errors else None
        noisy = bool(dps and se and max(dps) < NOISY_BEST_GAIN_SE * se)
        remarks = list((notes or {}).get(run, []))
        if noisy:
            remarks.append(f'best gain {max(dps):.1f} DPS is under {NOISY_BEST_GAIN_SE}× an agent\'s measurement error '
                           f'(±{se:.2f}): shares are mostly noise')
        runs.append({'run': run, 'build': group[0].get('build'), 'round': group[0].get('round'), 'agents': len(group),
                     'best_gain_pct': best, 'best_gain_dps': max(dps) if dps else None, 'noisy': noisy,
                     'winner': next((row['agent'] for row in group if row.get('selected_winner')), None),
                     'included': run not in exclude, 'notes': remarks})
    rows = ranked([row for row in every if row['run'] not in exclude])
    result = summary(rows)
    by_run = []
    for factor, levels in FACTORS:
        for level in (*levels, None):
            cells = {}
            for run in sorted({row['run'] for row in rows}):
                shares = [row['holdout_share_of_best'] for row in rows if row['run'] == run and row['factors'].get(factor) == level]
                cells[run] = sum(shares) / len(shares) if shares else None
            by_run.append({'factor': factor, 'level': level or 'none', 'runs': cells})
    agents = [{'run': row['run'], 'agent': row['agent'], **{factor: row['factors'].get(factor) or 'none' for factor, _ in FACTORS},
               'claim_pct': row['factors'].get('claim_pct'), 'gain_dps': row.get('holdout_gain_dps'),
               'gain_pct': row.get('holdout_gain_pct'), 'share': row['holdout_share_of_best'], 'rank': row['rank'],
               'finalist': bool(row.get('finalist')), 'winner': bool(row.get('selected_winner')),
               'evaluations': row.get('evaluations')} for row in rows]
    return {**result, 'design': design(), 'runs_table': runs, 'by_run': by_run, 'agents_table': agents,
            'factors': [factor for factor, _ in FACTORS], 'outcome': (
                'Share: an agent\'s raid best\'s gain on independent fights as a share of the best such gain in its run '
                '(1 = matched the run\'s best). Rank: the share of the run\'s other agents it beat on those fights (0.5 is '
                'average). Effects: one least squares fit of the share on every factor\'s levels, with the control '
                '(no sentence) as the reference, and the claim\'s signed size.')}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--history', type=Path, default=ROOT / 'docs/prompt-results.jsonl')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    result = summary(read_history(args.history))
    if args.json:
        print(json.dumps(result, indent=1))
        return
    print(f"{result['agents']} agents in {result['runs']} runs")
    fmt = lambda v, se: '—' if v is None else f'{v:.3f}' + (f' ± {se:.3f}' if se is not None else '')
    for row in result['levels']:
        print(f"{row['factor']:9} {row['level']:12} {row['agents']:4}  share of best {fmt(row['share'], row['share_se']):16} "
              f"rank {fmt(row['rank'], row['rank_se'])}")
    if result['effects']:
        print('\nMain effects on the share of the best gain (control levels and no claim are the reference):')
        for row in result['effects']:
            print(f"  {row['term']:22} {row['estimate']:+.3f} ± {row['se']:.3f}")


if __name__ == '__main__':
    main()
