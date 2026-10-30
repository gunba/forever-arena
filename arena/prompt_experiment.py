"""Summarise the factorial prompt experiment: how each instruction changed what agents found.

    python3 arena/prompt_experiment.py [--history docs/prompt-results.jsonl] [--json]

Every agent of a `--prompt-experiment` run got one level of each factor (prompt_styles.FACTORS). The outcome is
the agent's within-run rank by its raid best's gain on independent fights (0 worst, 1 best; an eliminated agent is
ranked by that gain too, since the raid checks every agent), which removes differences between runs. For each factor
the table gives each level's agents, mean rank and mean independent gain, and the main effects come from one least
squares fit of rank on every factor's levels (the control is the reference) and the claim's signed size.
"""
import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from prompt_styles import FACTORS, read_history

ROOT = Path(__file__).resolve().parents[1]


def ranked(rows):
    """Rows of factorial runs with a within-run rank by independent gain."""
    runs = defaultdict(list)
    for row in rows:
        gain = row.get('holdout_gain_pct')
        if row.get('prompt_mode') == 'factorial' and row.get('factors') and isinstance(gain, (int, float)) and math.isfinite(gain):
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
    """Least squares main effects on rank: intercept, one column per non-control level, the claim's signed size."""
    names = ['intercept'] + [f'{factor}={level}' for factor, levels in FACTORS for level in levels] + ['claim_pct']

    def features(row):
        f = row['factors']
        x = [1.0] + [1.0 if f.get(factor) == level else 0.0 for factor, levels in FACTORS for level in levels]
        pct = f.get('claim_pct') or 0
        return x + [pct if f.get('claim') == 'better' else -pct if f.get('claim') == 'worse' else 0.0]

    x = [features(row) for row in rows]
    y = [row['rank'] for row in rows]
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
            rank, rank_se = mean_se([row['rank'] for row in group])
            gain, gain_se = mean_se([row['holdout_gain_pct'] for row in group])
            table.append({'factor': factor, 'level': level or 'none', 'agents': len(group), 'rank': rank, 'rank_se': rank_se,
                          'gain_pct': gain, 'gain_pct_se': gain_se})
    return {'agents': len(rows), 'runs': len({row['run'] for row in rows}), 'levels': table, 'effects': effects(rows)}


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
        print(f"{row['factor']:9} {row['level']:12} {row['agents']:4}  rank {fmt(row['rank'], row['rank_se']):16} "
              f"gain {fmt(row['gain_pct'], row['gain_pct_se'])}%")
    if result['effects']:
        print('\nMain effects on rank (control levels and no claim are the reference):')
        for row in result['effects']:
            print(f"  {row['term']:22} {row['estimate']:+.3f} ± {row['se']:.3f}")


if __name__ == '__main__':
    main()
