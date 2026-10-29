# Arena

A round is one raid: every agent gets the same starting build and a workspace of its own, proposes builds
and scores them with the simulator through `./sim`. A raid leader agent writes each agent's opening
prompt and messages agents during the round. There is no time limit: when every agent has finished, the
two agents with the highest best search scores go to sudden death and the rest are eliminated. The two
finalists can read each other's conversations and search on; the winner is the finalist whose best build
does better on independent fights, and it becomes the next round's starting point.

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

Main options: `--agents` (10); `--fights` per score (1,000) and `--confirm-fights` for the independent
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
./sim finish [--plateau --note '...']
./sim rival                      # sudden death only: the rival's conversation as rival.md, its builds and theories
./sim gear [SLOT] [--sort STAT] [--search TEXT] [--top N]
./sim enchants SLOT              # weapon, shield, head, chest, ...
./sim consumes [TYPE] [--search TEXT]
./sim buffs                      # roster, party, chosen buffs and the rules they must fit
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
identity bounds and forbidden actions, the option allow list, the raid budget (`raid.py`) and the engine's
legality check (gear policy, equip rules, enchants, consumable stacking, race and professions). Each
rejection names the rule. A candidate whose rotation adds simulator warnings the starting build did not
have is rejected too. The encounter, roster and player scenario settings cannot change.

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

The agents' tasks are written when the leader submits its prompts; the round waits for it. The leader
stays through the round. `./lead nudge` records a message with its style and prints the subagent IDs to
send it to; the leader sends the same text with `agent_send`. The report is written to
`leader/report.json`, so it works after the evaluator has stopped.

## Raid and sudden death

Every agent searches until it finishes with `./sim finish` (a plateau finish with a note is always
accepted). Nothing is timed and nobody is cut off; a caller wakes an agent that returns without finishing.
When every agent has finished, the evaluator ranks them by best search score (ties go to fewer scores),
records each agent's raid best, marks the top two as finalists and the rest as eliminated with their
places, writes `sudden-death.json` and emits `sudden_death`. The launcher writes each finalist's message
to `agents/<agent>/sudden-death.txt` and lists the finalists with their subagent IDs; the caller sends the
message to each finalist and records it in `sudden-death-sent.json`. In headless mode the launcher resumes
the two sessions itself.

In sudden death `./sim rival` renders the other finalist's Pi session (its messages, commands and results)
as `rival.md`, and lists its scored builds and theories; running it again picks up what the rival has done
since. Eliminated agents' `./sim` stops accepting work. When both finalists have finished, the independent
checks run and the round ends.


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
search and independent gains, whether it reached sudden death, and the finalist's final gain. The
dashboard's Prompt study page summarises them by style, family, claim and message style. The ranks are
descriptive: builds, rounds and messages differ, and a claim is not a measurement.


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
paired comparison with no multiplicity correction, for the prompt study and the ledger. The two finalists'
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

`dashboard.py --runs ~/.cache/forever-arena/runs --port 8767` serves the runs as a raid: the target dummy
with the baseline, the phase and rules, the raid leader's latest message, a unit frame per agent (best
gain, theory, prompt style), a damage meter with the sudden-death cut, the race of best gains over time,
how each prompt family is doing, the leader's orders next to each agent's search and independent results,
and a combat log of new bests, rejections, theories, whispers and raid warnings. Clicking an agent shows
its prompt, the leader's messages, its theories, every score and its exact task. A suite shows its builds
and the pause button; `#study` shows the prompt study. It runs as `arena-dashboard.service`.

Each run directory pins the engine, the upstream commit, the profile, the gear policy, the talent data and
the evaluator source by hash, and keeps the tasks, every candidate and its per-fight results, the leader's
prompts, messages and report, `sudden-death.json`, and `summary.json`, `leaderboard.json` and
`metrics.jsonl`. `collect_reports.py` gathers agents' `./sim report` notes into
`docs/apl-search-reports.jsonl`.
