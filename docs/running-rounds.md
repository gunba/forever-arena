# Running rounds

How to set up the arena on your own machine and run rounds with the models you choose. The design of a
round (raid, raid leader, sudden death, ledger) is in [arena/README.md](../arena/README.md); the engine,
profiles and gear policy are in the [top-level README](../README.md).

## Set up

Linux or macOS (on Windows, use WSL2). Clone with `git clone https://github.com/gunba/forever-arena.git`, then:

```sh
tools/setup.sh
```

It checks for git, Python 3.11+ and Go (installing Go into `~/.local/share/go` when missing), fetches the
pinned WoWSims Forever simulator into `upstream/`, builds `build/arena-sim` and runs one short simulation.
Without a system `protoc` it uses upstream's npm package instead, which needs Node.js 20+ and npm. Running it
again skips what is done. Run state (rounds, caches, gear searches) goes to `~/.cache/forever-arena`; set
`FOREVER_ARENA_STATE` to put it elsewhere.

Headless rounds need [Pi](https://pi.dev): `npm install -g --ignore-scripts @earendil-works/pi-coding-agent`.
Run `pi` once and `/login` to a provider (a ChatGPT, Copilot or other plan, or an API key), or set the
provider's key in the environment (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`,
`OPENROUTER_API_KEY`, ...). `pi --list-models` shows the models you can use.

## Dashboard

```sh
tools/dashboard.sh               # in a terminal; open http://127.0.0.1:8767/
tools/dashboard.sh --install     # or as a systemd user service, started now and at login (Linux)
```

It reads the runs under the state folder and shows each round's agents, scores, conversations and winner.
`arena/search.py` starts one itself on `--port` (8767) when none is listening, and refuses to start when a
dashboard on that port serves another state folder.

## Choose the model

Every agent of a round uses the model given by `--model provider/id` (any model from `pi --list-models`) at
`--reasoning` (off, minimal, low, medium, high, xhigh or max). Set `FOREVER_ARENA_MODEL` to change the default.
Stronger models find more, and each agent can use a lot of tokens: an agent works until it can find nothing
better. Start with a few agents and `--parallel` to limit how many run at once (cost and rate limits).

## Run a round headless

The launcher starts the agents itself as `pi` processes, one per workspace, and resumes the finalists for
sudden death. Headless rounds have no raid leader (it needs messaging between agents).

```sh
python3 arena/search.py --list                       # the profiles
python3 arena/search.py --build warrior_fury --agents 4 --parallel 2 --challenge \
  --model anthropic/claude-sonnet-5 --reasoning high
```

The launcher prints its events as JSON lines and the run folder it uses (`<state>/runs/<build>-<time>`, or
`--run DIR`). `--fights` (1,000) is the fights per score and `--confirm-fights` those of the independent check;
`--threads` (20) and `--cpus` bound the simulator's CPU use (by default it leaves CPUs 0-3 free on machines with
12 or more). When the round ends, the winner is in `<run>/winner-request.json`, with its confirmed gain against
the start in `<run>/summary.json`. The launcher exits with status 1 when no build beat the start on the
independent fights; the round's record is still complete. After a confirmed gain:

```sh
python3 arena/profiles.py promote <run>      # the winner becomes the profile's starting build
tools/sim-link.py PROFILE                    # a WoWSims link that opens the build in the web sim
python3 arena/search.py --build warrior_fury --continue-from <run> --agents 4 --challenge --model ...
```

The web sim runs upstream's latest code, so its DPS can differ from the arena's pinned engine. Run one round at a
time unless you have the cores for more; the simulator uses every thread it is given.

## Run a round with your own agent harness

With `--external-agents` the launcher prepares each workspace and waits for the caller to start the agents.
Use this when the agents should be subagents of your own coding agent (Pi with a subagent extension, Claude
Code, Codex or another harness), or when you want the raid leader. The coordinating agent:

1. Starts the launcher and reads its JSON events from standard output.
2. `leader_needed`: starts a fresh agent on the text of `<run>/leader/task.txt` (skip with `--no-leader`).
3. `agents_needed` or `search_started`: starts one fresh agent per `<run>/agents/agent-NN/task.txt`, working in
   that folder, and records each in `<run>/subagents.json`: a list of
   `{"workspace": "agent-01", "status": "fulfilled", "value": {"id": "<the harness's agent ID>"}}`.
4. An agent that stops before running `./sim finish`: tells it to continue. The raid cannot end until every
   agent has finished.
5. `sudden_death`: sends each finalist the text of its `message` file (`<run>/agents/<agent>/sudden-death.txt`) and
   adds the workspace to `<run>/sudden-death-sent.json` (a JSON list). `winner_stage`: sends the winner its message.
6. `time_warning`: sends the message to the listed agents. `time_up`: stops the listed agents.
7. `search_complete`: the round is over; promote the winner as above.

For a suite of rounds (`arena/suite.py`), `python3 arena/pending_agents.py SUITE_DIR` lists what is still to
start or send. Pass task texts and messages on exactly as written: the prompts are part of what the arena measures. The leader sends its own messages to
agents; in a harness where agents cannot message each other, run with `--no-leader`. Time limits
(`--raid-minutes`, `--sudden-death-minutes`, `--winner-stage-minutes`) apply in this mode only.

## Gear without agents

`tools/gear-search.py PROFILE profiles/banks/single.json --refit` searches a profile's gear, enchants and set
bonuses slot by slot on the simulator alone, with no model cost; `--deny IDS` refuses items for one search and
`--out FILE` keeps the result. `THREADS` and `WORKERS` set its parallelism.

## Designs without agents

Agents start from one build and mostly improve that build. `tools/evolve.py SETUP OUT` first evolves several warrior
designs side by side (Mortal Strike, two-handed Fury, a shield and so on), each in an island of its own, by random
changes to talents, rotation and weapons. Islands that stay far behind stop early. Give a round the best result as its
start, or the results of several designs as the starts of several rounds.

## Rules that keep results comparable

- `upstream/` is never edited; `tools/update-upstream.sh` moves it to upstream's latest version between rounds.
  A new engine starts a new comparison: scores before and after an update are not comparable.
- The evaluator refuses illegal builds with the rule named: talents, items that are not yet obtainable under
  `profiles/gear-policy.json`, profile restrictions, unique clashes, consumables that do not stack.
- Search scores are exploratory; only the independent check on separate fights confirms a gain.
