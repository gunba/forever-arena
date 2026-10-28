# Arena

A round gives several independent agents the same starting build and a workspace each. They propose
builds, score them with the simulator through `./sim`, and the best of each agent is checked on separate
fights; the best confirmed build is the round's winner and the next round's starting point. A leader agent
writes each agent's prompt and taunts them during the round, and the agent with the lowest best DPS is
shut down at a fixed interval.

The launcher prepares the run and runs the evaluator. It cannot create conversation agents: with
`--external-agents` it waits for the caller (the `simulator-search` Pi skill) to start a real subagent on
each `task.txt`; without it, it starts headless `pi` processes itself.

```sh
python3 arena/search.py --list
python3 arena/search.py --build hunter_mm --agents 6 --external-agents --leader --challenge --elimination-minutes 15
python3 arena/search.py --build warrior_fury --continue-from ~/.cache/forever-arena/runs/<previous run> --external-agents --leader --challenge
python3 arena/search.py --build mage_fire --goal 'Explore a build centred on Ignite.' --agents 3
python3 arena/suite.py --builds hunter_mm,warrior_fury
```

Main options: `--agents` (5) and `--parallel` (5); `--fights` per score (1,000) and `--confirm-fights` for the
independent check (default: the search count, or the parent's); `--threads` (20) and `--cpus`; `--leader`
with `--leader-minutes` (15) for its prompts; `--elimination-minutes` and `--survivors` (half, at least
two); `--challenge` for competitive prompts chosen from recorded outcomes, or `--prompts FILE` with one
prompt per agent; `--focus` and `--goal` add an instruction to every task; `--combination-lead` makes the
last agent merge the others' compatible gains; `--budget` and `--agent-seconds` set optional limits;
`--allow-plateau` lets agents finish with `./sim finish --plateau`; `--model` and `--reasoning`
(`openai-codex/gpt-6.1-terra`, high). `--input` takes a complete `RaidSimRequest` instead of a profile and
`--candidate` overrides parts of the starting build.

## Workspace

Each agent's workspace holds `candidate.json` (the starting build), `README.md`, `talents.json`,
`rules.json`, the run's `catalog.json` and the `sim` command:

```sh
./sim score candidate.json
./sim score variant.json --note 'what changed'
./sim validate variant.json
./sim status [--offset 10]       # recent results, rank, next elimination
./sim theory 'What limits this build and how the next candidates test it'
./sim report 'An idea the APL cannot express, or a suspected simulator issue'
./sim finish [--plateau --note '...']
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

## Leader

With `--leader` the launcher emits `leader_needed` and prepares `leader/`: `task.txt`, `brief.md` (the
build, the baseline, the elimination schedule, the prompt history and a suggested plan) and `./lead`:

```sh
./lead brief
./lead prompts prompts.json      # one {agent, prompt, style, family, claimed_target_pct} per agent
./lead status                    # every agent's state, best DPS and gain
./lead nudge agent-03 'message'  # queued for the agent and shown on the dashboard
./lead report 'what moved the agents'
```

The agents' tasks are written when the leader submits, or from the suggested plan after
`--leader-minutes`. The leader stays through the round, reading `./lead status`; `./lead nudge` records a
message and prints the agent's subagent ID, and the leader sends the same text with `agent_send` (at most
three per agent, five minutes apart).

## Elimination

With `--elimination-minutes N`, every N minutes the working agent with the lowest best DPS is shut down
(ties go to the one with fewer scores) until `--survivors` remain. Only agents that have worked a full
interval are compared; finished agents are safe. The launcher emits `agent_eliminated`, the agent's
`./sim` stops accepting work, and the caller stops its subagent. Its scores stay on the board, but only
finished agents' best builds go to the independent check, and eliminated agents rank last in the prompt
history.

## Prompt selection

With `--challenge` (or the leader's suggested plan) each agent gets one competitive prompt: a sentence
claiming that a rival reached a higher DPS by some approach. `prompt_styles.py` holds the styles in ten
families: talents, rotation, resources, proc timing, whole fight, theory, gear, consumables, raid buffs and
whole kit. A style's score is the share of same-run agents its agents beat by independently checked gain
in `docs/prompt-results.jsonl`, shrunk toward the average. For each run the launcher draws a plausible
score for every style (Thompson sampling) and takes the best draws, uses no style twice in a run until
every style has been used, and gives one family at most a third of the agents. Claims are drawn from +14%
to +25%. `manifest.json` records each agent's style, family and claim, and `collect_prompt_results.py`
adds every outcome to the history. The ranks are descriptive: builds, rounds and steering differ, and a
claim is not a measurement.

## Build ledger

Each run starts with `ledger.jsonl` and `LEDGER.md`: numbered findings from the earlier rounds of its
lineage, also placed at the end of every task. A completed round adds one finding per finalist with its
idea, the agent's theory, a change summary naming spells and items, the search and holdout readings, and
the conclusion: kept, confirmed but not kept, rejected (with the reason) or unchecked. Entries are never
edited; a correction is a new entry pointing back (added automatically when the engine or encounter
changes along the lineage). `ledger.py show RUN` prints it; `ledger.py correct RUN --refers N --reason
'...'` adds a correction by hand before the next round.

## Results and statistics

Search scores are exploratory. All candidates share one search bank of fights so differences are paired;
each agent's best is then compared with the baseline on a separate holdout bank. `summary.json` records
paired gains, standard errors and familywise one-sided 95% lower bounds across the finalists; a candidate
is confirmed only if its bound is above zero. The best confirmed candidate, or the baseline if none, is
exported as `winner-candidate.json` and `winner-request.json`; `profiles.py promote RUN` writes it into the
profile. Choosing the winner on the holdout makes its reported effect potentially optimistic. In a
`--continue-from` lineage each round uses fresh seeds, and the rounds share a 5% familywise error budget
(0.05/[r(r+1)] in round r). Results hold for the pinned engine, profile, encounter and gear policy.

## All builds

`suite.py` runs rounds for every profile (or `--builds`): by default 6 agents per build and 5 builds at a
time, 4 simulator threads per build, 1,000 search and 5,000 confirmation fights, a leader per round and an
elimination every 15 minutes. It emits `leader_needed`, `agents_needed` and `agent_eliminated`;
`pending_agents.py SUITE_DIR` lists the leaders and agents still to be started, leaders first. A build
stops after a round with no confirmed improvement, or when its finalists' upper bounds fall below 0.25%;
`stop-policy.json` in the suite directory sets these per build (`unconfirmed_rounds`,
`stop_on_statistical_plateau`). The dashboard's pause button lets running rounds finish and starts no new
ones. `--shared-suite` and `--reference-shard` let a second coordinator take over queued builds of a running
suite.

## Dashboard and files

`dashboard.py --runs ~/.cache/forever-arena/runs --port 8767` serves the runs: the 8-bit arena scene (the
Warchief, the agents, their theories, eliminations, the boss), scores, prompts, exact tasks, candidate
changes, confirmations, the ledger and machine load. It runs as `arena-dashboard.service`.

Each run directory pins the engine, the upstream commit, the profile, the gear policy, the talent data and
the evaluator source by hash, and keeps the tasks, every candidate and its per-fight results, the leader's
prompts and messages, and `summary.json`, `leaderboard.json` and `metrics.jsonl`. `collect_reports.py`
gathers agents' `./sim report` notes into `docs/apl-search-reports.jsonl`.
