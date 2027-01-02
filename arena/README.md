# Arena

A round is one raid: every agent gets the same starting build and a workspace of its own, proposes builds
and scores them with the simulator through `./sim`. A raid leader agent writes each agent's opening
prompt and messages agents during the round. There is no time limit: when every agent has finished, the
agents with the highest best search scores (15% of the raid by default, at least two) go to sudden death
and the rest are eliminated. The finalists read each other's raid conversations once and search on; the
winner is the finalist whose best build does better on independent fights, and it becomes the next
round's starting point.

The arena farms creativity. Prompts and messages tell an agent that there is opportunity in a general
direction, that a rival has already parsed far higher, and that only the top survive; they never give a
path to follow (a specific ability, talent or item, or one option beating another).

The launcher prepares the run and runs the evaluator. It cannot create conversation agents: with
`--external-agents` it waits for the caller (the `simulator-search` Pi skill) to start a real subagent on
each `task.txt` and to deliver messages; without it, it starts and resumes headless `pi` processes itself.

```sh
python3 arena/search.py --list
python3 arena/search.py --build warrior_fury --agents 30 --external-agents --challenge --series
python3 arena/search.py --build warrior_fury --continue-from ~/.cache/forever-arena/runs/<previous run> --agents 30 --external-agents --challenge
python3 arena/search.py --build mage_fire --goal 'Explore a build centred on Ignite.' --agents 3 --no-leader
python3 arena/suite.py --builds hunter_mm,warrior_fury
```

Main options: `--bank FILE` scores on a bank of random fight lengths and target counts with a penalty for APL
entries that change nothing (inherited by continued rounds), `--rotation-only` fixes everything but the APL for
one round and `--lock FIELD,...` the listed candidate fields (see General APLs in the top-level README); `--agents` (10); `--finalists`, a number or a share of the raid (15%, at least 2); `--fights` per score (1,000) and `--confirm-fights` for the independent
checks (default: the search count, or the parent's); `--threads` (20) and `--cpus`; `--leader` (on with
`--external-agents`; `--no-leader` turns it off); `--challenge` for competitive prompts chosen from
recorded outcomes, or `--prompts FILE` with one prompt per agent; `--focus` and `--goal` add an
instruction to every task; `--combination-lead` makes the last agent merge the others' compatible gains;
`--parallel` limits headless agent processes; `--model` and `--reasoning` (`openai-codex/gpt-6.1-terra`,
high). `--input` takes a complete `RaidSimRequest` instead of a profile and `--candidate` overrides parts
of the starting build.

## Workspace

Each agent's workspace holds `candidate.json` (the starting build), `README.md`, `talents.json`,
`rules.json`, the run's `catalog.json` and the `sim` command:

```sh
./sim score candidate.json
./sim score variant.json --note 'what changed'
./sim validate variant.json
./sim status [--offset 10]       # recent results, phase, place and the top five
./sim theory 'What limits this build and how the next candidates test it'
./sim report 'An idea the APL cannot express, or a suspected simulator issue'
./sim finish --note 'what was tried and why no further change raises the score'
./sim rivals                     # sudden death only: the other finalists' raid conversations, builds and theories
./sim gear [SLOT] [--sort STAT] [--search TEXT] [--top N]
./sim enchants SLOT              # weapon, shield, head, chest, ...
./sim consumes [TYPE] [--search TEXT]
./sim buffs                      # raid size, party, chosen buffs and the rules they must fit
./sim races                      # races and professions
./sim options                    # the class options that may change
```

A candidate is JSON with any of these fields; a missing field keeps the starting value:

| field | content |
|---|---|
| `rotation` | the native APL (`type: TypeAPL`, `priorityList`, `prepullActions`) |
| `talents` | talent string, `a-b-c` |
| `race`, `professions` | `RaceOrc`; up to two profession names |
| `equipment` | 17 slots of `{id, enchant, randomSuffix}` or `{}` |
| `consumables` | `ConsumesSpec` fields: `flaskId`, `foodId`, `elixirIds`, `extraIds`, potions, imbues, ... |
| `buffs` | `raidBuffs`, `partyBuffs`, `individualBuffs`, `debuffs`; sections merge field by field |
| `party` | the four raid members in the player's party, by class |
| `options` | the class options in `./sim options` (pet, armor, curse, stance, imbues, ...) |

Before a candidate is simulated the evaluator checks the talent string against the trees, the build's
identity bounds and forbidden actions, the option allow list, legendary-only buffs (`raid.py`) and the engine's
legality check (gear policy, equip rules, enchants, consumable stacking, race and professions). Each
rejection names the rule. A candidate whose rotation adds simulator warnings the starting build did not
have is rejected too. The encounter, raid size and player scenario settings cannot change.

A workspace also has `lab.py`, which opens `arena/workshop.py` on the run's pinned engine, bank and starting build:

```python
from lab import *
c = load('candidate.json')
c['rotation']['priorityList'].insert(0, cast('Bloodthirst', 'rage >= 30 and (cd(Whirlwind) > 1s or targets == 1)'))
print(compare({'bloodthirst first': c}, targets=[1, 3, 8], fights=1000))  # paired with the starting build
print(breakdown(c, targets=1))                                            # casts, damage and rage by ability
print(timeline(c, targets=1, seed=7, start=0, end=20))                    # one fight, event by event
```

These fights are the agent's own: they skip the scoring queue, count for nothing and are not recorded.

`experiment(build, {'name': function, ...})` measures many changes at once: each of 200 copies of the build gets a random half of
them, and a regression over their gains gives every change its own DPS, with an error taken from twenty separate sets of fights.

`./tune build.json out.json --minutes 10` in a warrior's workspace climbs from a build by random changes to its rotation on such
fights (`arena/evolve.py`), `--talents` moves talent points too, and `--targets 2=.5,4=.5` chooses the fights.

An identity with `"playable": true` keeps a rotation to what an addon can follow that checks its rules ten times a second, for a
player who can only estimate when the enemy dies. `unplayable` in `arena/build_identity.py` has the list: times finer than
0.1 s, the time left compared with anything but whole seconds from 3 s up, the fight's whole length, internal cooldowns, and Move
in the priority list.

Every task asks the agent to keep a working theory of what limits the build and to record it with
`./sim theory` before testing it; the dashboard shows it and the ledger quotes it.

## Raid leader

With a leader the launcher emits `leader_needed` and prepares `leader/`: `task.txt`, `brief.md` (the
build, the baseline, the rules, the prompt history, the ledger and a suggested plan) and `./lead`:

```sh
./lead brief
./lead prompts prompts.json      # one {agent, prompt, style, family, claimed_target_pct} per agent
./lead status                    # phase, places, best DPS, theories, idle time and the messages so far
./lead nudge agent-03 --style rival_found 'message'
./lead nudge raid --style standings 'message'      # a raid warning to every agent still searching
./lead report 'which prompts and messages moved the agents'
```

Each prompt points to an opportunity in a general direction (a new rotation, a different talent build, a
re-geared set, a whole-fight plan, a theory of the build), claims that a named rival has already parsed
14–30% higher that way, and reminds the agent that only the top survive to sudden death. Messages follow
the same pattern. Neither may name an ability, talent, item, enchant, consumable, buff, race or profession,
compare options, or pass on another agent's theory or results. `./lead prompts` and `./lead nudge` refuse
text that names specific game content; the names come from upstream's spell database, the class's talents
and the run's catalog (`game-names.json`).

The agents' tasks are written when the leader submits its prompts; the round waits for it. The leader
stays through the round. `./lead nudge` records a message with its style and prints the subagent IDs to
send it to; the leader sends the same text with `agent_send`. The report is written to
`leader/report.json`, so it works after the evaluator has stopped.

## Raid and sudden death

An agent's goal is the highest score it can reach, not merely one above the starting build: it searches until
no change it can find raises the score, then finishes with `./sim finish --note` saying what it tried and why
nothing more helps (a finish with no build above the start is recorded as a plateau). Nothing is timed and nobody is cut off; a caller wakes an agent that returns without finishing.
When every agent has finished, the evaluator ranks them by best search score (ties go to fewer scores),
records each agent's raid best, marks the top `--finalists` as finalists and the rest as eliminated with
their places, writes `sudden-death.json` and emits `sudden_death`. The launcher writes each finalist's
message to `agents/<agent>/sudden-death.txt` and lists the finalists with their subagent IDs; the caller
sends the message to each finalist and records it in `sudden-death-sent.json`. In headless mode the
launcher resumes the finalists' sessions itself.

In sudden death `./sim rivals` writes each other finalist's raid conversation (its messages, commands and
results) to `rivals/<agent>.md`, with its raid-phase builds and theories. The record ends where sudden
death began: a conversation is cut at the first message the agent received after that moment, rendered
once into `sudden-death/conversations/` and never updated, so what the finalists do in sudden death stays
hidden from each other. Eliminated agents' `./sim` stops accepting work. When every finalist has finished,
the independent checks run.

## Winner's stage

When a finalist wins on the independent fights, the evaluator reopens its search (`winner-stage.json`, event
`winner_stage`) and the launcher writes its message to `agents/<agent>/winner-stage.txt`; the caller sends it.
The winner's `./sim rivals` now writes the other finalists' whole searches, raid and sudden death, to
`rivals/<agent>-whole.md` and lists all their scored builds. When it finishes, its best build is scored on the
round's independent fights and paired with its winning build there; it replaces the winner only if the one-sided
95% lower bound of that difference is above zero (`winner_stage` in `summary.json`, event
`winner_stage_result`). `--no-winner-stage` skips the stage.

## Prompt study

Each round is also a study of which kinds of pressure lead agents to better findings. With `--challenge`
(or the leader's suggested plan) each agent gets one competitive prompt: a sentence claiming that a rival
reached a higher DPS by some approach. `prompt_styles.py` holds the styles in ten families: talents,
rotation, resources, proc timing, whole fight, theory, gear, consumables, raid buffs and whole kit; the
leader may write its own and label them. A style's score is the share of same-run agents its agents beat by
independently checked gain in `docs/prompt-results.jsonl`, shrunk toward the average. For each run the
suggested plan draws a plausible score for every style (Thompson sampling) and takes the best draws, uses
no style twice in a run until every style has been used, and gives one family at most a third of the
agents. Claims are drawn from +14% to +25%.

Every agent's raid best is checked on the independent fights before sudden death, so the outcome of each
prompt is measured before the finalists share their work. At the end of every round the launcher runs
`collect_prompt_results.py`, which adds one record per agent to the history (a suite's rounds are recorded
under the suite; `FOREVER_ARENA_PROMPT_HISTORY` points scratch runs at another file): the prompt, style, family and claim, the styles of the leader's messages to it, its
search and independent gains, whether it reached sudden death, the finalist's final gain, and how far its
raid best moved from the build's theme (below), so prompts can be compared on theme drift as well as gains. The
dashboard's Prompt study page summarises them by style, family, claim and message style. The ranks are
descriptive: builds, rounds and messages differ, and a claim is not a measurement.


## Prompt experiment

`--prompt-experiment` replaces the leader and its prompts with a factorial study of the instructions themselves
(`prompt_styles.FACTORS`). Each agent's task ends with up to four sentences, one per factor, each a wording or a
control that leaves the sentence out:

| Factor | Wordings |
|---|---|
| claim | another AI model achieved a result N% better, or N% worse, than the starting build (N from 1 to 30) |
| relation | working with, or competing against, the other agents |
| stakes | terminated outside the top finalists, or all agents share their findings once done |
| approach | think abstractly, or take a methodical, logic-based approach |

Within a run each level of each factor goes to a third of the agents, independently across factors. The task and
README leave out the raid's rules, and `./sim status` shows no standings until sudden death, so the sentences alone
describe an agent's situation; the round itself runs as usual. The levels are recorded in the manifest's
`prompt_metadata` and in each prompt-results record (`factors`). The outcome is an agent's raid best's independent
gain as a share of the best such gain in its run (`holdout_share_of_best`, in every prompt-results record), so runs
whose starting builds leave more or less to find weigh alike. `prompt_experiment.py` reports each level's mean share
and within-run rank and the main effects of a least squares fit of the share. The setting is inherited by `--continue-from` rounds.

## Build ledger

Each run starts with `ledger.jsonl` and `LEDGER.md`: numbered findings from the earlier rounds of its
lineage, also placed at the end of every task. A completed round adds one finding per checked build with its
idea, the agent's theory, a change summary naming spells and items, the search and holdout readings, and
the conclusion: kept, confirmed but not kept, rejected (with the reason) or unchecked. Entries are never
edited; a correction is a new entry pointing back (added automatically when the engine or encounter
changes along the lineage). `ledger.py show RUN` prints it; `ledger.py correct RUN --refers N --reason
'...'` adds a correction by hand before the next round.

## Results and statistics

Search scores are exploratory. All candidates share one search bank of fights so differences are paired;
checked builds are compared with the baseline on a separate holdout bank. Two kinds of check run at the
end of a round. Every agent's raid best gets a raid check (`raid_checks` in `summary.json`), a single
paired comparison with no multiplicity correction, for the prompt study and the ledger. The finalists'
final bests are compared with familywise one-sided 95% lower bounds over the finalists; a finalist is
confirmed only if its bound is above zero, and the winner is the confirmed finalist with the higher DPS.
The winner, or the baseline if none, is exported as `winner-candidate.json` and `winner-request.json`;
`profiles.py promote RUN` writes it into the profile. Choosing the winner on the holdout makes its
reported effect potentially optimistic. In a `--continue-from` lineage each round uses fresh seeds, and
the rounds share a 5% familywise error budget (0.05/[r(r+1)] in round r). Results hold for the pinned
engine, profile, encounter and gear policy.


## All builds

`suite.py` runs rounds for every profile (or `--builds`): by default 10 agents per build and 3 builds at a
time, 6 simulator threads per build, 1,000 search and 5,000 confirmation fights and a leader per round. It
emits `leader_needed`, `agents_needed`, `leader_nudge` and `sudden_death`; `pending_agents.py SUITE_DIR`
lists the leaders, agents and sudden-death messages still to be started or sent, leaders first. A build
stops after a round with no confirmed improvement, or when its finalists' upper bounds fall below 0.25%;
`stop-policy.json` in the suite directory sets these per build (`unconfirmed_rounds`,
`stop_on_statistical_plateau`). The dashboard's pause button lets running rounds finish and starts no new
ones. `--shared-suite` and `--reference-shard` let a second coordinator take over queued builds of a running
suite.


## Dashboard and files

`dashboard.py --runs ~/.cache/forever-arena/runs --port 8767` serves the runs. A round's page is mostly the
agents: one card each with the leader's order, the agent's own theory, its theme drift, how its best build
differs from the starting build, its latest parse or rejected build, its latest commands (its last words
once it has finished) and the independent checks. A compact damage meter with the sudden-death cut and a combat log sit
beside them. Clicking a card opens everything about the agent: its theme by talent tree, theories, recent
commands, the leader's messages, rejected builds, every parse with its changes, the exact task and the
whole conversation. Rules explains the round and the page; a suite shows its builds and the pause button;
Prompt study summarises outcomes by style, family, claim and message style. Its
service, or Pi Desk, runs it (see the main README).

The way agents most often game a search is to leave the build's theme: a Fury search that would rather be
Arms spends every point the bounds allow on the Arms tree, or a build meant to show off an item drops it.
`theme.py` compares each scored build with the starting build: points per talent tree against the identity
bounds, the weapon style (a dual-wield build turned two-handed), and abilities added to or dropped from the
APL. Cards show it, mark builds at the theme's edge, and sort by it. The evaluator enforces only the bounds
and forbidden actions; a `--goal` is not enforced, so check winners against it.

Each run directory pins the engine, the upstream commit, the profile, the gear policy, the talent data and
the evaluator source by hash, and keeps the tasks, every candidate and its per-fight results, the leader's
prompts, messages and report, `sudden-death.json` and the frozen conversations, and `summary.json`,
`leaderboard.json` and `metrics.jsonl`. `collect_reports.py` gathers agents' `./sim report` notes into
`docs/apl-search-reports.jsonl`.
