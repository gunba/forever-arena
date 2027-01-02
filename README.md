# Forever arena

Model agents compete to find higher-DPS builds for WoW Forever. Every score comes from the official
[WoWSims Forever](https://github.com/wowsims/forever) simulator, run unmodified from the `upstream/`
submodule. An agent may change everything a player chooses: the APL, talents, race, professions, gear,
enchants, consumables, the raid buffs and debuffs its raid can provide, its party and its class options.

```
upstream/          wowsims/forever, pinned; never edited
engine/            Go module around upstream: arena-sim sim | bank | batch | check | catalog | export
tools/             build.sh, update-upstream.sh, presets/ (exports upstream's preset builds)
profiles/          the maintained build profiles, gear-policy.json, upstream-presets/ (their references)
arena/             launcher, evaluator, leader, suite, ledger, dashboard; see arena/README.md
docs/              prompt-results.jsonl (prompt outcomes), simulator-issues.md (what agents must not rely on)
```

Run state lives outside the repository, in `~/.cache/forever-arena/` (`runs/`, `cache/`); set
`FOREVER_ARENA_STATE` to move it. To set up a clone and run rounds on your own models, see
[docs/running-rounds.md](docs/running-rounds.md) (`tools/setup.sh`, `tools/dashboard.sh`).

## Build

```sh
git submodule update --init
tools/build.sh --ui          # Go protos, upstream's node_modules and TS protos, then build/arena-sim
tools/presets/export.sh      # upstream's DPS preset builds -> build/upstream-presets/
```

`build.sh` refuses to build when upstream has changes to tracked files. Everything it generates (Go and
TypeScript protobuf code, `node_modules`, `ui/generated`) is ignored by upstream's own `.gitignore`. Go
caches go to `~/.cache/go-mod` and `~/.cache/gopath`; Go itself comes from `PATH` or
`~/.local/share/go/bin`. The launcher rebuilds the engine when it is missing.

`build/arena-sim` takes protojson `RaidSimRequest` files:

- `sim --request R --output O [--threads N] [--policy P]` runs the simulation (split across threads with
  upstream's own concurrency helpers) and adds the rotation warnings the UI would show. With a policy it first
  checks the character and writes `{"error", "legality"}` instead of simulating an illegal one.
- `bank --request R --bank B --output O [--results DIR] [--threads N] [--policy P]` scores the request on a fight bank:
  scenarios of N identical copies of the request's first target, each with fights of random length on consecutive
  seeds, every fight's DPS multiplied by its scenario's scale. It reports each scenario's fights and their lengths
  (recomputed from the simulator's labeled random stream), the rotation warnings and the casts. With `"ablate": true`
  it also removes each APL entry in turn (pre-pull actions, priority list items, group items and sequence steps) and
  lists the entries whose removal leaves every fight's DPS unchanged: each is screened alone on the first fights of
  every scenario, then the survivors are removed together on the whole bank one at a time, so of two entries that
  stand in for each other only one is listed. Hidden entries are always listed.
- `batch --requests F.jsonl --bank B --output O.jsonl [--policy P] [--values] [--threads N]` scores many requests, one a
  line, on the same bank in one process: a line of DPS and scenarios each, with every fight's DPS when `--values` is
  set. Starting the engine takes as long as a few hundred fights, so searches over many small scores run here
  (`run_batch` in `arena/bank.py`).
- `check --request R --policy P` lists everything that makes the first player illegal; `check --requests F.jsonl`
  does it for many requests, a line of `{"legal", "problems"}` each.
- `catalog --request R --policy P` lists what that player may use: items by slot with stats, sources and
  faction; enchants by slot; consumables by type and stacking group; races and professions; and the
  currently equipped items whether or not they are allowed.
- `export --request R [--json J] [--url U]` prints a WoWSims link that opens the first player's build, with
  its buffs, debuffs and encounter, in the web sim, and writes the same settings as JSON for Import > JSON.
  `U` is the sim page, e.g. `https://www.wowsims.com/forever/warrior/dps/`. The web sim runs upstream's
  latest master, so its DPS can differ from the pinned engine's.
- `import --url U [--output O]` reverses export: it writes the `RaidSimRequest` a WoWSims share link describes
  (the player alone in its party, with the link's buffs, debuffs and encounter).

## Keeping up with upstream

```sh
tools/update-upstream.sh           # or a commit/branch: tools/update-upstream.sh origin/master
```

It moves `upstream/` to the latest master, rebuilds the engine and the preset exports, prints upstream's
commits, how upstream's presets changed against the ones each profile came from, and each profile's legality
and DPS against the previous check. Nothing is committed. Then:

- profiles without promoted arena winners can simply be re-imported: `arena/profiles.py import`;
- for profiles with winners, decide whether upstream's change (a new rotation line, a preset item swap)
  should be carried in by hand, then `arena/profiles.py drift build/upstream-presets --accept`;
- commit the submodule bump with the profile changes.

Runs record the upstream commit and the engine's hash, and a run lineage starts a new comparison when the
engine changes, so results from different upstream versions are never mixed.

### Items upstream does not have yet

New loot (the raids that opened on 9 Dec 2026) reaches Wowhead from players' game caches before it reaches the
game files upstream reads. The project tool `.pi/tools/wowhead_items.js` collects Wowhead's records in Chrome: list
rows of new item ids, the loot lists of the open raids' creatures (Hyjal Summit, the Barrow Deeps, Onyxia), and
tooltips. Raid loot that reuses classic item ids (Vis'kag, Deathbringer, Eskhandar's pieces) is read from its
tooltip. `tools/wowhead-items.py` turns them into `engine/items/wowhead.json`: stats, bonuses against creature types
and in areas, the creatures that drop each item, and "Chance on hit" damage procs, which the engine simulates at an
assumed one a minute (Wowhead states no rate). Effects it cannot model (uses, bonuses at night or in water, set
bonuses upstream lacks) are listed under `unmodelled` there, and the item counts its stats alone. The engine embeds the
file (`engine/extraitems.go`), and `tools/build.sh` merges it into `build/db.json`, the database the Python tools
read. An item upstream adds later keeps upstream's record. The gear policy admits these items as any other item of
their id and level; a profile admits ones above its item level cap (the raids' item level 75 drops) with
`allow_items`. The caps themselves keep out classic content Forever has not opened (Naxxramas crafts, Ahn'Qiraj
and Blackwing Lair quest rewards). Links of builds that wear them open in the web sim without those items.

`tools/gear-search.py` finds a build's best gear by single swaps and set combinations; `tools/slot-ranking.py` ranks
every legal item for chosen slots (weapons, rings) against a build, each alone in its slot. Both change a weapon's
stone for its counterpart (weightstone or sharpening stone) when a swap needs the other kind. `arena/evolve.py` evolves
several warrior designs side by side (talents, rotation and weapons together), to find starts for a round that are far
from the best known build.

## Profiles

`profiles/<key>.json` is one DPS build: the full simulator request, the raid it plays in, its identity
(the bounds that keep a search on this build) and where it came from. `arena/profiles.py`:

```sh
arena/profiles.py list               # keys, labels and talents
arena/profiles.py import [--only K]  # (re)import upstream presets; refused for profiles with promoted winners
arena/profiles.py check              # every profile legal and simulating; DPS and change since the last check
arena/profiles.py drift DIR          # upstream preset changes against profiles/upstream-presets
arena/profiles.py promote RUN        # write a run's confirmed winner into its profile
```

An import takes upstream's preset (its gear, talents, rotation or simple rotation, consumables, buffs and
spec options), sets the standard 300-second fight, trims the buffs to the raid and replaces anything the
gear policy or the engine's legality check rejects. A replaced item gets the legal item of the same kind
that gives most of the removed item's damage stats (healing power, armor and resistances ignored); an
on-use item with no stats is matched against the whole build's stats. Every change is listed under
`origin.changes`.

Identity: a talent tree with at least 11 points keeps at least its points minus 3; every other tree may
gain at most 3. Some profiles set their own rule instead: Fury and Feral keep at least 21 points in their tree (Fury
also dual wields), Arms may take any talents as long as it wields a two-hander, and `warrior` (started from the best
Fury build) may take any talents and weapons. A continued round applies the
profile's current rule. Ranged Hunter profiles also forbid melee attacks and white swings; the weave and melee
Hunter builds are separate profiles. Promotion does not move the bounds: they stay anchored to the
imported build, so a lineage cannot drift into another spec a few points per round.

## Legality

What a character may use is checked by the engine (`engine/legality.go`) against upstream's own class,
race, slot and equip tables plus `profiles/gear-policy.json`:

- items: slot, class and armor/weapon proficiency, class allow lists, faction, required profession,
  unique-equipped and unique-category limits, valid random suffixes, a two-hander leaving the off hand empty;
- obtainability, which upstream does not model (its database stamps every item phase 1): classic raids not
  yet open (Molten Core, Blackwing Lair, both Ahn'Qirajs, Zul'Gurub, Naxxramas and the other listed zones)
  are excluded, as are classic items above item level 66, new Forever items (id 200000 and up) above 71,
  and legendaries. `tools/forevergear-policy.py` fills `deny`, `deny_enchants`, `alliance_only` and
  `horde_only` from ForeverGear's availability data (Wowhead's Forever database): items and enchants that
  open only with content after launch (Onyxia's Lair quest rewards, Zul'Gurub and Ahn'Qiraj rewards, the
  Silithus Field Duty rewards), placeholder items, PvP gear above a rank (`--pvp-rank`; every rank is open
  by default), and the faction of honor-rank gear and
  battleground reputation rewards, which upstream does not record. The tool also carries the cases reported
  by hand: placeholder enchants, items made from closed raids' materials, single-faction quest rewards.
  `tools/crafter-policy.py` fills `crafter_only`: items that bind when picked up and only one profession makes,
  which need that profession (from Wowhead's Forever tooltips; upstream does not record binding). Run them
  again when content opens; `allow` overrides single cases;
- enchants: must fit the item's slot and type, class and profession;
- consumables: each field takes its own kind; consumables in the same stacking group (the simulator would
  silently keep only the first) are rejected, and only one flask;
- race and professions: the class must be able to be that race, at most two professions;
- the rotation: it may cast only spells the simulator marks castable from a rotation (the web sim's menus offer only
  those); a spell the game casts itself, such as Heroic Strike's strike behind its next-swing queue, is refused.

## Raid buffs

WoWSims simulates only the player; the rest of the raid is the buffs and debuffs the request switches on,
and the simulator decides which of them stack. The arena adds no limit of its own: any combination is
allowed except effects that need a legendary nobody can have yet (Atiesh, Thunderfury). `arena/raid.py`
holds the tables; `./sim buffs` shows them to agents.

The fight itself is fixed per profile: the 300-second single-target encounter against a level 63
raid boss, the raid's size, the distance to the target and the reaction time from upstream's preset.

## General APLs

A search with `--bank profiles/banks/general.json` scores every build on a bank of fights of random length
(1–300 s, so openers and short fights count as they do in the game; lineages begun before 31 October 2026 used
60–360 s; `profiles/banks/warrior.json` also starts a sixth of each target count's fights at each of 0, 10, 20, 30,
40 and 50 rage, and guards the 300 s single-target parse: a build that would become an agent's best is also
scored on 1,000 fights of one target for exactly 300 s, and is not promoted if it is reliably worse there than the
starting build; holdout checks report the parse too) against 1–5 copies of the profile's target (half the fights single-target, an eighth at each other
count), so an APL tuned to one fight length or one target count loses. A fight's score is its DPS times its target
count's scale, the starting build's single-target DPS over its DPS at that count, measured once on a 25,000-fight
calibration bank when a lineage starts (`reference_dps` and `scales` in `rules.json`), so the starting build scores
its single-target DPS and each count weighs by its share of fights. A bank without single-target fights
(`profiles/banks/raid_few.json`, `raid_many.json`) scales to its fewest targets instead. Every APL entry whose removal changes no fight of
the bank costs 0.5% of the score (`unused_entry_penalty_pct`); scores list those entries, and break the paired gain
down by target count and by fight length. The starting build is cleaned of unused entries on the calibration bank
and on the round's search bank before the round. The bank is inherited by `--continue-from` rounds, with the
lineage's scales. `--rotation-only` fixes everything but the APL for one round, and `--lock race,equipment,...` fixes
the listed candidate fields; neither is carried over.

A bank's targets have no creature type unless the bank sets `mob_type` (a WoWSims MobType name such as
`MobTypeUndead`): upstream's Raid Target is Mechanical, and against it gear with a bonus against Mechanical targets
won rounds it would lose on most bosses.

`bare_adds` leaves the raid's Expose Armor, Sunder Armor and Faerie Fire off every enemy but the first in a share of the
multi-target fights, because raids keep them on the enemy they focus (`engine/bareenemy.go`). A warrior's own Sunder Armor
stacks on such an enemy. `profiles/banks/raid_packs.json` does so in 75% of them: raid logs of 17 to 30 December 2026 show
1,364 armor on the enemy attacked and 3,053 on the others.

`replays` makes a bank fight logged boss fights. Each replay has the boss's name, the fight's length and, for every place beside
the boss, when enemies stood there within the player's reach and whether they had the raid's debuffs; in the simulator they
come and go at those moments, give or take 2 s, and the fight lasts 92 to 108% of the logged one (`engine/loggedadd.go`).
Every boss has the same share of the fights and the same weight, and scores list the gains `by_boss`. The number of targets in
an APL is then the number in reach at that moment. `profiles/banks/raid_replays.json` holds 35 kills of the 21 raid bosses from 23
to 30 December 2026: one enemy is in reach 64% of the time, two 18%, more the rest, and most of the others live 5 to 30 s.

A bank's `metric` is what a fight scores: `dps` (the default), `tps` or `tps_min` (a tank's threat on its
least-threatened target). A tank bank can also set `defense_floor` (a defense skill every gear set the build can
wear must reach, or the build is not legal) and `effective_health` (each fight's threat is multiplied by the build's
effective health over the starting build's, so a percent of either counts alike; the calibration records the
starting build's as `effective_health_reference`). Effective health is health over the share of a boss's hit the
armor lets through, from the character sheet before combat. `profiles/banks/tank_eh.json` is the tank bank with a
440 floor (no crits from a level-63 boss) and effective health. The levelling banks and profiles (`profiles/banks/warrior_levelling.json`,
`profiles/warrior_levelling_*.json`) scored pulls fought until the mobs' pooled health was gone, over the pull's
whole time including the walk to it and eating back the damage. WoWSims dropped fights that end on health
(7b667d65ca), so they hold the November 2026 levelling winners but can no longer be run.

## Running the arena

A round is one raid of agents on one build, led by a raid leader agent that writes their prompts and
messages them. Each phase has a time limit (`--raid-minutes` 120, `--sudden-death-minutes` 45,
`--winner-stage-minutes` 30; 0 for none): after it `./sim` refuses new scores and the agents still searching
count as finished. Every `./sim` result shows the time left; `--time-warnings` (minutes left, none by
default) adds coordinator messages. When every agent has finished, the top agents (15% by default) go to sudden death, read
each other's raid conversations and search on, and the finalist whose build does better on independent fights
wins. See `arena/README.md`. In short:

```sh
python3 arena/search.py --list
python3 arena/search.py --build warrior_fury --agents 30 --external-agents --challenge --series
python3 arena/suite.py                       # every DPS build, 10 agents each, 3 builds at a time
python3 arena/dashboard.py --runs ~/.cache/forever-arena/runs --port 8767
```

The dashboard is at http://127.0.0.1:8767/. `tools/dashboard.sh --install` runs it as a user service; on the
maintainer's computer Pi Desk runs it instead (Dashboards, Forever Arena).
