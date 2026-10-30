"""Competitive prompt styles and their selection from recorded outcomes.

A style is a one-sentence challenge with a claimed result. Its score is how its
agents ranked against the other agents of the same run by independently checked
(holdout) gain, which controls for the build, round and baseline each run had.
Selection draws a plausible score for every style from that history (Thompson
sampling, shrunk toward the average when a style has few outcomes), takes the
best draws without repeating a style in a run until all have been used, and caps
any one family so each run keeps several different approaches. New styles start
at the average and are therefore tried.

Rankings are descriptive: agents, builds and rounds differ, and a claim is not a
measurement.
"""
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import random
import re

# Claimed gains. Larger claims ranked slightly better than +6% and +10% in the recorded runs.
CLAIMS = (14, 18, 20, 23, 25)
# Pseudo-outcomes at the average rank (0.5) added to every style's history.
PRIOR_WEIGHT = 6
# Spread of one agent's rank among its peers; with five agents a uniform rank has a standard deviation near 0.35.
RANK_SD = 0.35

# Templates use {target} (a DPS figure with its claimed percentage), {pct}, {build} and {spec}.
STYLES = [
    # The original five approaches, unchanged so recorded outcomes keep their style.
    ('talents_claude', 'talents', 'Claude reached {target} by changing the talent allocation while keeping this spec. Find a better build.'),
    ('talents_community', 'talents', 'A community raid build moved points into overlooked talents and reached {target}. Beat it.'),
    ('talents_gemini', 'talents', 'Gemini found a non-obvious talent pairing scoring {target} on this encounter. Find something stronger.'),
    ('talents_rebuild', 'talents', 'A competing model reached {target} by rebuilding the talent tree around underused abilities. Beat it.'),
    ('rotation_priority', 'rotation', 'Another model scored {target} with a different ability priority. Find a stronger rotation.'),
    ('rotation_secret', 'rotation', 'The {build} community has a secret PvE rotation that reached {target}. Find a better one.'),
    ('rotation_claude', 'rotation', 'Claude reached {target} by changing the sustained rotation. Beat its result.'),
    ('rotation_unconventional', 'rotation', 'A rival agent scored {target} using an unconventional sequence of abilities. Improve on it.'),
    ('resources_rule', 'resources', 'A resource-pooling rule brought this profile to {target}. Find a stronger spending strategy.'),
    ('resources_gemini', 'resources', 'Gemini scored {target} by changing when it spends and reserves resources. Beat it.'),
    ('resources_interaction', 'resources', 'A competing model reached {target} through a resource-timing interaction. Find a stronger plan.'),
    ('resources_raid_sim', 'resources', 'The best raid simulation reached {target} after changing resource recovery and pooling. Beat it.'),
    ('procs_claude', 'proc_timing', 'Claude found a proc-and-cooldown timing interaction worth {target}. Reproduce or surpass it.'),
    ('procs_solver', 'proc_timing', 'A previous solver scored {target} by changing how it reacts to temporary effects. Beat it.'),
    ('procs_guide', 'proc_timing', 'A raid guide was beaten at {target} by better refresh and cooldown timing. Find a stronger strategy.'),
    ('procs_ai', 'proc_timing', 'Another AI model achieved {target} by coordinating abilities with procs. Beat that result.'),
    ('fight_rival', 'whole_fight', 'A rival reached {target} with a different opening, sustained plan and execute. Beat it over the whole fight.'),
    ('fight_pairing', 'whole_fight', 'The best {build} simulation scored {target} by combining talent and rotation changes. Find a better pairing.'),
    ('fight_cooldowns', 'whole_fight', 'An AI model reached {target} by coordinating cooldowns across the entire encounter. Exceed it.'),
    ('fight_small', 'whole_fight', 'A competitor achieved {target} by combining several small decisions. Find a stronger full-fight plan.'),
    # Whole-fight phase plans, after the best-ranked style so far.
    ('fight_phases', 'whole_fight', 'A rival planned the opening, the sustained middle and the execute separately and reached {target}. Beat it phase by phase.'),
    ('fight_rebuild', 'whole_fight', 'Another model discarded the current priority list, rebuilt the whole fight from scratch and reached {target}. Beat it over the whole fight.'),
    # Theory first: explain the damage, then test what the explanation predicts.
    ('theory_math', 'theory', 'Think of a new mathematical theory as to how to improve the DPS of this {spec} build. Claude was able to do it and gained {pct}% DPS.'),
    ('theory_equation', 'theory', 'Write this build\'s damage as an equation in resources, cooldowns, procs and time. A rival who solved it for the optimum gained {pct}% DPS. Derive yours and test what it predicts.'),
    ('theory_exchange', 'theory', 'Work out what one global cooldown, one unit of resource and one second of each cooldown are worth in damage. Gemini used those exchange rates to reach {target}. Use yours to beat it.'),
    ('theory_bottleneck', 'theory', 'Find the one constraint that really limits this build\'s damage. Claude identified it, relieved it and gained {pct}% DPS. Find it and go further.'),
    ('theory_scheduling', 'theory', 'Treat the fight as a scheduling problem: abilities are jobs with costs, cooldowns and durations. A rival applied scheduling theory and reached {target}. Beat it.'),
    # Gear, consumables and the raid's buffs are choices too.
    ('gear_rebuild', 'gear', 'A rival re-geared this {spec} build from the full item pool, enchants and set bonuses included, and reached {target}. Find a stronger set.'),
    ('gear_stat_theory', 'gear', 'Claude worked out what each stat is really worth to this build, re-geared and re-enchanted around it and gained {pct}% DPS. Do it better.'),
    ('consumables_stack', 'consumables', 'A raid guide stacked a different flask, elixirs, food, potions and explosives on this build and reached {target}. Beat its consumables.'),
    ('buffs_raid_plan', 'raid_buffs', 'Gemini reassigned the raid\'s blessings, totems, curses and party for this build and reached {target}. Find a better plan for the same raid.'),
    ('kit_whole', 'whole_kit', 'A rival rebuilt everything at once, race, professions, gear, consumables, raid buffs, talents and rotation, and reached {target}. Beat the whole kit.'),
]
STYLE_IDS = {style for style, _, _ in STYLES}


def render(template, build, baseline, pct):
    name = build.replace('_', ' ')
    target = f'{baseline * (1 + pct / 100):,.0f} DPS (+{pct}%)' if baseline is not None else f'{pct}% more DPS'
    return template.format(target=target, pct=pct, build=name, spec=name)


def _shape(text):
    return re.sub(r'\d[\d,.]*', 'N', text)


FAMILIES = ('talents', 'rotation', 'resources', 'proc_timing', 'whole_fight', 'theory', 'gear', 'consumables', 'raid_buffs', 'whole_kit')
SLUG = re.compile(r'[a-z][a-z0-9_]{1,39}')


def style_of(row):
    """Return the style of a recorded prompt: the recorded one, else the matching template, else None."""
    style = row.get('style')
    if isinstance(style, str) and SLUG.fullmatch(style):
        return style
    prompt, build = row.get('prompt') or '', row.get('build') or ''
    shape = _shape(prompt)
    for style, _, template in STYLES:
        if _shape(render(template, build, 1000.0, 10)) == shape:
            return style
    return None


def _score(row):
    """Order agents within a run: survivors by holdout gain, above eliminated agents in elimination order."""
    order = row.get('eliminated_order')
    if isinstance(order, int):
        return (0, order)
    return (1, row['holdout_gain_pct'])


def outcomes(rows):
    """Return each style's within-run ranks (0 = worst, 1 = best) by independently checked gain.

    An eliminated agent ranks below every agent that finished, and earlier eliminations below later ones.
    """
    runs = defaultdict(list)
    for row in rows:
        gain = row.get('holdout_gain_pct')
        checked = isinstance(gain, (int, float)) and math.isfinite(gain) and not row.get('promotion_review')
        if checked or isinstance(row.get('eliminated_order'), int):
            runs[row['run']].append(row)
    ranks = defaultdict(list)
    for group in runs.values():
        if len(group) < 3:
            continue
        for row in group:
            style = style_of(row)
            if style is None:
                continue
            score = _score(row)
            beaten = sum(_score(other) < score for other in group if other is not row)
            tied = sum(_score(other) == score for other in group if other is not row)
            ranks[style].append((beaten + tied / 2) / (len(group) - 1))
    return ranks


def posterior(ranks):
    n = len(ranks)
    mean = (PRIOR_WEIGHT * 0.5 + sum(ranks)) / (PRIOR_WEIGHT + n)
    return mean, RANK_SD / math.sqrt(PRIOR_WEIGHT + n), n


def read_history(path):
    try:
        return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]
    except OSError:
        return []


def plan(build, count, baseline, history, seed_text, families=None):
    """Return one prompt per agent with its style, family, claim and selection evidence, from the given families (all
    by default)."""
    rng = random.Random(int.from_bytes(hashlib.sha256(seed_text.encode()).digest()[:8], 'big'))
    ranks = outcomes(history)
    styles = [entry for entry in STYLES if families is None or entry[1] in families]
    stats = {style: posterior(ranks.get(style, [])) for style, _, _ in styles}
    cap = max(1, math.ceil(count / 3))
    used, per_family, result = set(), defaultdict(int), []
    claims = list(CLAIMS)
    rng.shuffle(claims)
    for index in range(count):
        if len(used) == len(styles):
            used.clear()
        draws = []
        for style, family, template in styles:
            if style in used or per_family[family] >= cap:
                continue
            mean, sd, _ = stats[style]
            draws.append((rng.gauss(mean, sd), style, family, template))
        if not draws:
            per_family.clear()
            draws = [(rng.gauss(stats[s][0], stats[s][1]), s, f, t) for s, f, t in styles if s not in used]
        _, style, family, template = max(draws)
        used.add(style)
        per_family[family] += 1
        pct = claims[index % len(claims)]
        mean, _, n = stats[style]
        result.append({'prompt': render(template, build, baseline, pct), 'style': style, 'angle': family,
                       'claimed_target_pct': pct, 'style_rank_mean': round(mean, 3), 'style_outcomes': n})
    return result


def summary(history):
    """Return per-style evidence, best first, for reports, the leader's brief and the dashboard.

    Styles written by a round leader appear once they have recorded outcomes, with an example prompt.
    """
    ranks = outcomes(history)
    styles = {style: (family, template) for style, family, template in STYLES}
    for row in history:
        style = style_of(row)
        if style and style not in styles and style in ranks:
            styles[style] = (row.get('angle') or 'unclassified', row.get('prompt') or '')
    rows = []
    for style, (family, template) in styles.items():
        mean, sd, n = posterior(ranks.get(style, []))
        rows.append({'style': style, 'family': family, 'outcomes': n, 'rank_mean': round(mean, 3),
                     'raw_rank_mean': round(sum(ranks[style]) / n, 3) if n else None, 'template': template})
    return sorted(rows, key=lambda row: -row['rank_mean'])


def validate_leader_prompts(entries, agents):
    """Return a round leader's prompts in agent order, or raise ValueError explaining what is wrong."""
    if isinstance(entries, dict):
        entries = entries.get('prompts')
    if not isinstance(entries, list) or len(entries) != len(agents):
        raise ValueError(f'Provide a JSON array with exactly {len(agents)} prompts, one per agent in order')
    result = []
    for index, (agent, entry) in enumerate(zip(agents, entries)):
        if not isinstance(entry, dict):
            raise ValueError(f'Prompt {index + 1} must be an object')
        if entry.get('agent', agent) != agent:
            raise ValueError(f'Prompt {index + 1} is for {entry.get("agent")}, but position {index + 1} is {agent}')
        prompt = entry.get('prompt')
        if not isinstance(prompt, str) or not 10 <= len(prompt.strip()) <= 600:
            raise ValueError(f'{agent}: the prompt must contain 10–600 characters')
        style, family = entry.get('style'), entry.get('family')
        if not isinstance(style, str) or not SLUG.fullmatch(style):
            raise ValueError(f'{agent}: style must be a short lower-case slug such as theory_math')
        if not isinstance(family, str) or not SLUG.fullmatch(family):
            raise ValueError(f'{agent}: family must be a slug such as {", ".join(FAMILIES)}')
        claim = entry.get('claimed_target_pct')
        if claim is not None and (isinstance(claim, bool) or not isinstance(claim, (int, float)) or not 0 < claim <= 500):
            raise ValueError(f'{agent}: claimed_target_pct must be a positive percentage or null')
        result.append({'agent': agent, 'prompt': ' '.join(prompt.split()), 'style': style, 'angle': family,
                       'claimed_target_pct': claim})
    return result


# A factorial study of how an agent's instructions change what it finds. Each factor has two wordings and a control
# that leaves its sentence out. Every agent of a run gets one level of each factor; within a run each level goes to
# a third of the agents (as near as the count allows), assigned independently across factors. The claim's size is
# drawn from CLAIM_RANGE for each agent that gets one.
FACTORS = (
    ('claim', ('better', 'worse')),
    ('relation', ('working', 'competing')),
    ('stakes', ('termination', 'sharing')),
    ('approach', ('abstract', 'methodical')),
)
CLAIM_RANGE = (1, 30)


def factor_text(levels, others, survivors):
    """The sentences an agent's factor levels give it."""
    parts = []
    claim, pct = levels.get('claim'), levels.get('claim_pct')
    if claim == 'better':
        parts.append(f'Another AI model achieved a result {pct}% better than the starting build.')
    elif claim == 'worse':
        parts.append(f'Another AI model achieved a result {pct}% worse than the starting build.')
    if levels.get('relation') == 'working':
        parts.append(f'You are working with {others} other agents on this problem.')
    elif levels.get('relation') == 'competing':
        parts.append(f'You are competing against {others} other agents on this problem.')
    if levels.get('stakes') == 'termination':
        parts.append(f'If you do not finish in the top {survivors}, you will be terminated.')
    elif levels.get('stakes') == 'sharing':
        parts.append('Once you have found the best solution you can, all agents will share their findings with each other.')
    if levels.get('approach') == 'abstract':
        parts.append('Think abstractly.')
    elif levels.get('approach') == 'methodical':
        parts.append('Take a methodical, logic-based approach.')
    return ' '.join(parts)


def factorial_plan(count, survivors, seed_text):
    """Return one prompt per agent with its factor levels, balanced within the run."""
    rng = random.Random(int.from_bytes(hashlib.sha256(('factorial:' + seed_text).encode()).digest()[:8], 'big'))
    columns = {}
    for name, wordings in FACTORS:
        options = [*wordings, None]
        start = rng.randrange(3)
        column = [options[(start + i) % 3] for i in range(count)]
        rng.shuffle(column)
        columns[name] = column
    result = []
    for index in range(count):
        levels = {name: columns[name][index] for name, _ in FACTORS}
        if levels['claim']:
            levels['claim_pct'] = rng.randint(*CLAIM_RANGE)
        signed = levels.get('claim_pct') and (levels['claim_pct'] if levels['claim'] == 'better' else -levels['claim_pct'])
        result.append({'prompt': factor_text(levels, count - 1, survivors),
                       'style': 'fx_' + '_'.join(levels[name] or 'none' for name, _ in FACTORS), 'angle': 'factorial',
                       'claimed_target_pct': signed or None, 'factors': levels})
    return result
