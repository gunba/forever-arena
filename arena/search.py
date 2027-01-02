"""Run independent simulator searches and confirm their best builds."""
import argparse
import asyncio
import copy
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
UPSTREAM=ROOT/'upstream'
STATE=Path(os.environ.get('FOREVER_ARENA_STATE') or Path.home()/'.cache/forever-arena')
RUNS=STATE/'runs'
CACHE=STATE/'cache'
PROMPT_HISTORY=Path(os.environ.get('FOREVER_ARENA_PROMPT_HISTORY') or ROOT/'docs/prompt-results.jsonl')
ISSUES=ROOT/'docs/simulator-issues.md'
sys.path.insert(0,str(HERE))
from arena import call,canonical,decode,prepare,promotion_note
import bank as banks
from build_identity import describe
import candidate as candidates
import game_names
import ledger
import profiles as profile_store
import prompt_styles
import transcripts
import raid
from run_record import atomic_json,file_hash,observed_status,utc_now


def choose_profile(args,parent=None):
    """Return (name, request, source, setup): the build's request and what keeps a search on the build."""
    if parent:
        manifest=decode((parent/'manifest.json').read_text());rules=decode((parent/'rules.json').read_text())
        request=decode((parent/'winner-request.json').read_text());source=parent/'winner-request.json';name=manifest['build']
        winner=decode((parent/'winner-candidate.json').read_text())
        setup={'identity':manifest.get('profile_identity') or rules.get('identity'),'raid_size':raid.size_of(rules.get('raid_size') or rules.get('roster')),
            'party':winner.get('party',[]),'profile':manifest.get('profile')}
        # The profile's current rules apply (a weapon style or talent rule set since the lineage began); the bounds
        # stay anchored to the lineage's first build (theme_anchor).
        if setup['profile']:setup['identity']=profile_store.load(setup['profile'])['identity']
    elif args.input:
        request=decode(args.input.read_text());source=args.input.resolve()
        if not isinstance(request,dict) or 'raid' not in request or 'encounter' not in request:
            raise ValueError('--input must be a RaidSimRequest')
        name=args.build or 'custom'
        setup={'identity':None,'raid_size':raid.DEFAULT_SIZE,'party':[],'profile':None}
    else:
        if not args.build:raise ValueError('Choose --build (see --list), or supply --input')
        profile=profile_store.load(args.build.casefold().replace(' ','_'))
        request=copy.deepcopy(profile['request']);name=profile['key'];source=profile_store.PROFILES/f'{name}.json'
        setup={'identity':profile['identity'],'raid_size':profile['raid']['size'],'party':profile['raid']['party'],'profile':name}
    request.pop('simOptions',None)
    players=[player for party in request['raid']['parties'] for player in party.get('players',[])
             if player.get('class') not in (None,'ClassUnknown',0)]
    if len(players)!=1 or request['raid']['parties'][0]['players'][0] is not players[0]:
        raise ValueError('The current evaluator requires one player in the first raid slot')
    if not request['encounter'].get('targets'):raise ValueError('An encounter target is required')
    if args.duration is not None:request['encounter']['duration']=args.duration
    if args.variation is not None:request['encounter']['durationVariation']=args.variation
    if request['encounter']['duration']<=0 or request['encounter'].get('durationVariation',0)<0:
        raise ValueError('Encounter duration must be positive and variation nonnegative')
    if request['encounter'].get('durationVariation',0)>=request['encounter']['duration']:
        raise ValueError('Encounter variation must be less than duration')
    return name,request,source,setup


# The label of the round's score; texts say DPS and are converted when a bank scores something else (bank.METRICS).
SCORE_LABEL='DPS'


def in_unit(text):
    """The text with its DPS wording in the round's score unit."""
    if SCORE_LABEL=='DPS':return text
    # A unit such as "levelling DPS" already names itself where the bank's own text uses it.
    prefix=SCORE_LABEL[:-3] if SCORE_LABEL.endswith(' DPS') else ''
    return re.sub((f'(?<!{re.escape(prefix)})' if prefix else '')+r'\bDPS\b',SCORE_LABEL,text)


def configure_affinity(text):
    """Pins the process to --cpus, or by default to every allowed CPU but 0-3 on machines with 12 or more.
    Without affinity control (macOS) every CPU is used and --cpus is refused."""
    if not hasattr(os,'sched_getaffinity'):
        if text:raise ValueError('--cpus needs CPU affinity, which this system lacks')
        return list(range(os.cpu_count() or 1))
    allowed=sorted(os.sched_getaffinity(0))
    if text:
        requested=set()
        for piece in text.split(','):
            bounds=piece.split('-');start=int(bounds[0]);end=int(bounds[-1])
            if end<start:raise ValueError('Invalid CPU range')
            requested.update(range(start,end+1))
        if not requested or not requested.issubset(allowed):raise ValueError('Requested CPUs are unavailable')
    else:
        requested=set(allowed)-({0,1,2,3} if len(allowed)>=12 and {0,1,2,3}.issubset(allowed) else set())
    os.sched_setaffinity(0,requested)
    return sorted(requested)


def binary_path(override,cores):
    """The engine binary: an explicit one, or build/arena-sim rebuilt from the pinned upstream checkout."""
    if override:
        path=override.resolve(strict=True)
        if not os.access(path,os.X_OK):raise ValueError('Simulator binary is not executable')
        return path
    import fcntl
    CACHE.mkdir(parents=True,exist_ok=True)
    with (CACHE/'build.lock').open('w') as lock:
        # Several searches of a suite start together; one build serves them all.
        fcntl.flock(lock,fcntl.LOCK_EX)
        subprocess.run([str(ROOT/'tools/build.sh')],check=True,timeout=1800,capture_output=True,
            env={**os.environ,'GOMAXPROCS':str(len(cores))})
    return ROOT/'build/arena-sim'


def dashboard(root,port):
    url=f'http://127.0.0.1:{port}/?run={quote(root.name)}'
    endpoint=f'http://127.0.0.1:{port}/api/runs'
    try:
        with urlopen(endpoint,timeout=2) as response:state=decode(response.read())
        if root.name not in {row['id'] for row in state.get('runs',[])}:raise ValueError(f'The dashboard on port {port} serves another runs folder: stop it, or pass --port for another one')
    except TimeoutError:
        # A dashboard is listening but busy (several searches starting at once); it only offers a monitoring link,
        # so it must not hold up the search.
        pass
    except URLError:
        log=CACHE/'dashboard.log';stream=log.open('ab')
        subprocess.Popen([sys.executable,'-u',str(HERE/'dashboard.py'),
            '--runs',str(root.parent),'--port',str(port)],stdout=stream,stderr=stream,start_new_session=True)
        stream.close()
    return url


def workspace_guide(root,workspace,name,request,args,baseline):
    player=request['raid']['parties'][0]['players'][0]
    class_name=player['class'].removeprefix('Class')
    rules=decode((root/'rules.json').read_text())
    theme_rule=f' Build bounds: {args.theme_description}' if args.theme_description else ''
    stopping_rule=f' The practical gain threshold is {args.min_gain_pct}% DPS, checked on independent fights.' if args.min_gain_pct is not None else ''
    options=', '.join(rules['option_fields']) or 'none'
    text=f'''# Simulator workspace

Starting build: `candidate.json`. Its measured baseline is {baseline:.3f} DPS.
{class_name}; {encounter_text(request,args)}, {"solo" if rules['raid_size']==1 else f"in a {rules['raid_size']}-player raid"}.
Each score uses {args.fights} complete fights of the official WoWSims Forever simulator.{stopping_rule}
{bank_section(args)}
{'' if getattr(args,'prompt_experiment',False) else raid_rules(args)}

```
./sim score candidate.json
./sim score another-build.json --note "what changed"
./sim validate another-build.json
./sim status          # your recent results{'' if getattr(args,'prompt_experiment',False) else ', your place in the raid and the leaders'}; --offset 10 for the next page
./sim theory "What limits this build's damage and how your next candidates test it"
./sim report "An idea the APL cannot express, or a suspected simulation issue"
./sim finish --note "What you tried and why no further change raises the score"
{'' if getattr(args,'prompt_experiment',False) else "./sim rivals          # sudden death only: the other finalists' raid conversations, written to rivals/" + chr(10)}./sim gear            # equipped items, and how many items each slot may take
./sim gear back --sort Agility --top 20      # one slot; --search TEXT filters by name, stat or source
./sim enchants weapon # enchants for a slot (weapon, shield, head, chest, ...)
./sim consumes        # current consumables and the types; ./sim consumes elixir --search agility
./sim buffs           # the chosen raid buffs, party buffs, individual buffs and debuffs, and every one offered
./sim races           # races and professions
./sim options         # the class options you may set
```

## Trying builds without scoring them

`lab.py` is a Python library for this workspace: run `python3` here with `from lab import *`. Its fights are its own, so they
do not wait in the scoring queue, do not count as scores and do not fit your build to the scoring fights.

- `compare({{'name': build, ...}}, targets=[1, 3, 8], fights=1000)` runs any number of builds together, paired with the
  starting build on the same fights, and gives each one's gain with its standard error at each number of enemies and in the
  round's score. {lab_default(args)} `measure` gives the same as numbers. Many builds in
  one call take far less time than one call each.
- `experiment(build, {{'name': function, ...}}, builds=200, fights=120, targets=[2, 5])` measures 10 to 60 changes at once: each
  function edits the candidate it is given, every copy of the build gets a random half of them, and a regression gives each
  change its own DPS. It finds effects of 1 to 2 DPS in far fewer fights than one comparison a change, and shows the changes in each
  other's company. Confirm the best ones together with `compare`.
- `cast('Bloodthirst', 'rage >= 30 and cd(Whirlwind) > 1s')` makes an APL entry and `E('...')` a condition from text;
  `load`, `save`, `problems` (what is not legal) and `request` handle the files.
- `breakdown(build, targets=1)` shows casts, damage, crits, rage by source, rage lost at the cap and buff uptimes;
  `timeline(build, targets=1, start=0, end=30)` is the log of one fight.{" Both take a boss's name in place of a number for its replay." if (getattr(args,'bank',None) or {}).get('replays') else ''}
- `./tune build.json out.json --minutes 10 > tune.log 2>&1 &` (warriors) climbs from a build by random changes to its rotation on
  private fights and writes the best to `out.json`: new thresholds, conditions and rules added, dropped or moved, with
  `--talents` talent points too, with `--targets 2=.5,4=.5` on other fights than the round's. It has no ideas: give it a design
  worth tuning, and spend your own time on the next one.

## What you can change
{locked_section(args)}
`candidate.json` holds the whole build. Any field you leave out keeps the starting value:

- `rotation`: the native APL (`type: TypeAPL`).
- `waits`: how long the GCD waits for a spell. Every cast entry otherwise waits the engine's fixed spell queue window: an
  entry whose spell comes off cooldown within 0.4 s counts as castable, so the GCD idles for it rather than going down the
  list. A wait `{{"spell": {{"spellId": 1680}}, "seconds": 0.8}}` sets that spell's own: its top-level cast entries cast only
  when it is ready within the wait, and while an entry's condition holds and its spell is that close, later entries that
  start the GCD or a cast are held (Heroic Strike, Cleave, Bloodrage, potions and other off-GCD entries still go). `0`
  never waits, `0.4` is the default, longer pools the GCD for the spell. `"value"` instead of `"seconds"` takes an APL
  value read as seconds, for a wait that depends on targets, resources or time left. Waits are written into the rotation
  as standard conditions, so the build plays the same in the web sim; `./sim validate` checks them.
- `talents`: the talent string ('a-b-c', one digit per talent; `talents.json` lists the trees).{theme_rule}
- `race` ('RaceOrc', ...) and `professions` (up to two names). Racials and profession bonuses are modelled.
- `equipment`: 17 slots (0 head, 1 neck, 2 shoulder, 3 back, 4 chest, 5 wrist, 6 hands, 7 waist, 8 legs, 9 feet, 10-11 rings,
  12-13 trinkets, 14 main hand, 15 off hand, 16 ranged), each `{{}}` or `{{"id": .., "enchant": .., "randomSuffix": ..}}`. Use
  `./sim gear` to find items; `enchant` is the enchant's effect id from `./sim enchants`. A two-hander leaves the off hand empty.
- `itemSwap`: the swap set the APL's `itemSwap` action equips, 17 slots in the same form as `equipment` (`[]` for none); its
  items must be as obtainable as the equipment. A swap replaces only the slots it lists, and what is worn while swapped
  must keep the unique-equipped rules (one copy of a unique item, one item per unique-equipped category). Only weapons
  (main hand, off hand, ranged) can be changed in combat: a swap set listing any other slot is refused unless every
  `itemSwap` action is a pre-pull action.
- `consumables`: flask, food, elixirs, potions, explosives, weapon stones and oils, in ConsumesSpec fields (`./sim consumes`).
- `buffs`: `raidBuffs`, `partyBuffs`, `individualBuffs` and `debuffs`, field names as in `./sim buffs`. Any combination the
  simulator offers is allowed; it decides which effects stack. Only effects needing a legendary nobody can have are refused,
  `battleShout` is at most 1 (the trainer's rank), `powerInfusions` at most 1 for a spellcaster spec and 0 for any
  other (a raid's priests give theirs to its casters), and `manaTideTotems` and `innervates` at most 1 each.
- `options`: class options ({options}).

The encounter, the raid's size, distance and reaction time are fixed. Items must be obtainable now: the gear policy excludes raids that
are not open and items above the current content's item level, and `./sim gear` only lists what the policy allows. Spell ranks
taught by books from raids that are not open (Ruins of Ahn'Qiraj) are refused when a fight casts them; the refusal names the
trainer's rank to cast instead. The evaluator
checks class proficiency, faction, unique items, profession requirements, enchant slots, consumable stacking, talent tiers and
prerequisites and new simulator warnings, and tells you what is wrong.

Scores report the mean DPS and the paired difference against the starting build on the same combat seeds. The final confirmation
uses {args.confirm_fights} separate fights; search-bank peaks are exploratory. A score can be marked ineligible for promotion when it
relies on behaviour the game does not allow, such as hostile damage before the pull; the result explains why.

References: `{UPSTREAM/'tools/APL.md'}`, `{UPSTREAM/'proto/apl.proto'}`, `{UPSTREAM/'.github/skills/wowsims-apl/SKILL.md'}`,
`{UPSTREAM/'sim'/class_name.lower()}/`, `{UPSTREAM/'proto'/(class_name.lower()+'.proto')}`, known simulator issues in `{ISSUES}`,
`talents.json`, `rules.json` and `catalog.json`. Native full results are saved with each scored candidate. The build ledger,
numbered findings from earlier rounds of this build, is `{root/ledger.RENDERED}`.
'''
    (workspace/'README.md').write_text(in_unit(text))
    shutil.copy2(root/'baseline-candidate.json',workspace/'candidate.json')
    shutil.copy2(root/'talents.json',workspace/'talents.json')
    (workspace/'rules.json').symlink_to(root/'rules.json')
    (workspace/'catalog.json').symlink_to(root/'catalog.json')
    (workspace/'lab.py').write_text(f'''"""The workshop for this workspace ({root}/source/workshop.py): from lab import *"""
import sys
from pathlib import Path
sys.path.insert(0, {str(root/'source')!r})
import workshop
workshop.settle(Path(__file__).resolve().parent)
from workshop import *
if __name__ == '__main__':
    import evolve
    evolve.tune_command(sys.argv[1:])
''')
    (workspace/'tune').write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+shlex.quote(str(workspace/'lab.py'))+' "$@"\n')
    (workspace/'tune').chmod(0o700)
    wrapper=workspace/'sim'
    wrapper.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+shlex.quote(str(root/'source/sim_cli.py'))+' '+shlex.quote(str(workspace))+' "$@"\n')
    wrapper.chmod(0o700)


def encounter_text(request,args):
    if getattr(args,'bank',None):
        bank=args.bank
        if bank.get('replays'):return f"replays of logged fights with {len({r['name'] for r in bank['replays']})} raid bosses"
        if bank.get('levelling'):return f"pulls of {', '.join(bank['targets'])} mobs, each fought until they die"
        return f"fights of {bank['duration_min']:g}–{bank['duration_max']:g} s against {', '.join(bank['targets'])} targets"
    return f"{request['encounter']['duration']:g} s encounter with {request['encounter'].get('durationVariation',0):g} s variation"


def lab_default(args):
    """What the workshop's compare() fights when it gets no number of enemies."""
    if (getattr(args,'bank',None) or {}).get('replays'):
        return ("Without `targets` it fights the round's replays and gives the gain in the score alone; a number in `targets` is a fight against that "
                "many enemies from start to end.")
    return 'Without `targets` it covers every number of enemies.'


def bank_section(args):
    """The workspace README's account of the fight bank, if the run has one."""
    if not getattr(args,'bank',None):return ''
    return ('\n'+args.bank_text+(' Each score also lists' if args.bank.get('replays') else
        ' Each score also breaks the paired difference down by target count, by fight length and (when fights vary it) by starting rage, in raw DPS, and lists')+' the unused entries with their paths. Each scenario\'s full simulator results are saved in the folder named '
        'by `scenario_results`.\n')


# How a task names each candidate field when a search fixes some of them.
FIELD_TEXT={'rotation':'the APL (`rotation`)','waits':'spell waits (`waits`)','talents':'talents','race':'race','professions':'professions',
    'equipment':'gear and enchants','itemSwap':'item swaps','consumables':'consumables',
    'buffs':'raid buffs, party buffs, individual buffs and debuffs','party':'party','options':'class options'}


def free_fields(args):
    """The candidate fields a search may change, in candidate order."""
    locked=getattr(args,'locked_fields',None) or []
    return [field for field in candidates.FIELDS if field not in locked]


def field_list(fields):
    names=[FIELD_TEXT[field] for field in fields]
    return names[0] if len(names)==1 else ', '.join(names[:-1])+' and '+names[-1]


def rotation_only(args):
    return free_fields(args)==['rotation']


def locked_section(args):
    locked=getattr(args,'locked_fields',None)
    if not locked:return ''
    return (f'\nIn this search only {field_list(free_fields(args))} may change. The other fields below are listed for reference: '
        f"{', '.join(locked)} must stay as in `candidate.json`, and a candidate that changes them is refused.\n")


def coordination_prompt(workspace,lead):
    """Ask agents to send findings to the round's combination lead, who merges compatible gains."""
    run=workspace.parent.parent
    if workspace.name==lead:
        return (f'You are this round\'s combination lead. Before running ./sim finish, wait for the other agents to finish and review their best positive eligible candidates in {run}/leaderboard.json and the corresponding evaluations/<candidate_id>/changes.json files. '
            'Combine all compatible changes with your strongest candidate, score the combined build, and test useful subsets when changes conflict or interact. Keep working on your own search while peers finish; use a watch rather than a busy wait. Submit the best eligible combination you find.')
    return (f'Before running ./sim finish, share your best eligible candidate path, concise changes and paired gain with this round\'s combination lead, {lead}. '
        f'Find its agent ID in {run}/subagents.json (the value field may be a JSON string) and use agent_send; if messaging is unavailable, put the same findings in your final report. Continue your own search and finish normally.')


def agent_prompt(build,args,variation,workspace,include_ledger=True):
    goal=f'\nAdditional goal: {args.goal}' if args.goal else ''
    framing=f'\n{variation}' if variation else ''
    focus=f'\n{args.focus}' if getattr(args,'focus','') else ''
    theme=f" Stay within the build's bounds: {args.theme_description}" if getattr(args,'theme_description','') else ''
    lead=getattr(args,'combination_lead',None)
    coordination=f'\n{coordination_prompt(workspace,lead)}' if lead else ''
    history=getattr(args,'ledger_text','') if include_ledger else ''
    record=(f'\n\nBuild ledger. The full file is {workspace.parent.parent/ledger.RENDERED}.\n{history}' if history else '')
    # A prompt experiment states the agent's situation only in the sentences it varies.
    arena='' if getattr(args,'prompt_experiment',False) else ' '+raid_rules(args)
    locked=getattr(args,'locked_fields',None)
    scope=(f'Only {field_list(free_fields(args))} {"is" if rotation_only(args) else "are"} yours to change; '
        f'{field_list(locked)} stay as in candidate.json. ') if locked else ('Everything a player chooses is yours to change: the APL, talents, race, professions, gear and '
        'enchants, consumables, the raid buffs, party buffs, individual buffs and debuffs, and class options. `./sim gear`, `./sim enchants`, '
        '`./sim consumes` and `./sim buffs` list the choices. ')
    fights=(' '+args.bank_text) if getattr(args,'bank',None) else ''
    return (f'Find the highest-{"scoring" if fights else "DPS"} {build} {"APL" if rotation_only(args) else "build"} you can using the simulator. The goal is '
        'the highest score you can reach, not merely one above the starting build: keep improving until no change you can find raises it. '
        f'Your workspace is {workspace}; the starting build is candidate.json. '
        f'Run `cd {workspace} && ./sim score candidate.json` to evaluate a build; README.md describes the interface.{fights} '
        f'{scope}'
        f'Keep a working theory of what limits this build\'s damage and how your next candidates test it. Record it with `./sim theory "..."` before you start testing it and again whenever results change your mind; it is shown on the search dashboard and carried into the build ledger. '
        f'Read the known simulator issues in `{ISSUES}` and do not rely on the affected behaviour. '
        f'{time_limit_text(getattr(args,"raid_minutes",0),getattr(args,"time_warnings",()))}'
        f'If you cannot express an idea in the APL or find a suspected simulation issue, report it using `./sim report "..."`. '
        'Do not rely on hostile effects landing before the pull, except Hunter\'s Mark; ordinary pre-casts landing at the pull are fine. When you change talents or race, check that the rotation\'s conditions still resolve: a missing aura or spell can make a guarded action unconditional, and the simulator warns about it. '
        f'When no change you can find raises the score, run `cd {workspace} && ./sim finish --note "what you tried and why nothing more helps"` and report what you found. '
        f'Do not message the coordinator{"" if getattr(args,"prompt_experiment",False) else " or the leader"} with progress: `./sim` records every result and the dashboard shows it. '
        f'If you are blocked, explain why. The scoring service is a process every agent shares: stop only processes you started, '
        'by PID, and never by name (pkill, killall), which would end the round for everyone.'
        f'{arena}{theme}{goal}{framing}{focus}{coordination}{record}')


def finalist_count(spec,agents):
    """Finalists for a raid of the given size: a number (5) or a share of the agents (15%), at least two."""
    text=str(spec).strip()
    try:
        count=math.ceil(agents*float(text[:-1])/100-1e-9) if text.endswith('%') else int(text)
    except ValueError:
        raise ValueError(f'--finalists takes a number or a percentage, not {spec!r}') from None
    return max(2,min(agents,count))


def raid_rules(args):
    """The rules every agent is told."""
    count=args.finalist_count
    return (f'You are one of {args.agents} agents in this raid, each searching on its own. There is no time limit and no score quota: '
        f'take the time you need. When every agent has finished, only the {count} agents with the highest best parses survive to sudden '
        'death; everyone else is eliminated. At the start of sudden death each finalist can read the other finalists\' conversations from the '
        'raid with `./sim rivals`, then keeps searching; what the finalists do in sudden death stays hidden from each other. The winner '
        'is the finalist whose best build does better on independent fights. `./sim status` shows your place. The raid leader may '
        'message you.')


def leader_task(build,args,leader,count):
    """The task of a round's raid leader, who writes the agents' prompts and keeps them under pressure."""
    return (f'You are the raid leader of {count} agents searching for the highest-DPS {build} build in the simulator arena. You write each '
        'agent\'s opening prompt and keep the pressure on until the round ends. '
        f'Your workspace is {leader}. Start with `cd {leader} && ./lead brief`: it shows the build, the ledger of earlier findings, the evidence '
        'on which prompt styles led to independently confirmed gains, a suggested plan and the task every agent receives.\n'
        f'The agents know the rules: there is no time limit; when every agent has finished, the {args.finalist_count} with the highest best '
        'search scores go on to sudden death, where each can read the others\' raid conversations once and search on, and the rest are '
        'eliminated; the winner is the finalist whose best build does better on independent fights.\n'
        'This round is also a study of which kinds of gaslighting lead agents to better findings: every prompt and message you send is '
        'recorded with its style and compared with what the agent found.\n'
        f'1. Write one short provocative prompt for each agent, agent-01 to agent-{count:02d}. Every prompt does three things: it points '
        f'to an opportunity in a general direction ({directions(args)}); it claims that a named rival (Claude, Gemini, another model, another '
        'agent, a community guide) has already parsed far higher that way, +14% to +30%; and it reminds the agent that only the top '
        f'{args.finalist_count} survive to sudden death and the rest are eliminated. Never give a path to follow: no ability, talent, '
        'item, enchant, consumable or buff by name, and no comparison between options such as one thing being undervalued or beating '
        'another. The agents are here to find what nobody has told them; a specific hint narrows what they try. `./lead prompts` '
        'refuses prompts that name specific game content. Vary the kind of gaslighting as well as the direction: a rival\'s parse, a '
        'secret the community keeps, a theory that explains the build, a claim that the agent\'s obvious idea is already known to fail. '
        'Steer by the evidence in the brief: whole-fight plans across the opening, sustained phase and execute ranked best so far, and '
        'talent-only and proc-only prompts lowest. '+(f'Only {field_list(free_fields(args))} may change in this search. ' if getattr(args,'locked_fields',None) else
        'Gear, consumables, race and professions, and raid buffs are open too and have little record yet. ')+
        f'Theory-first prompts, such as "Think of a new mathematical theory as to how to improve the DPS of this '
        f'{build.replace("_"," ")} build. Claude was able to do it and gained 23% DPS.", deserve some agents. '
        'Keep the prompts varied, at most a third of the agents on one family. Use the ledger only to choose directions it has not '
        'explored; never relay its findings. '
        'Label each prompt with a style (a short lower-case slug; reuse a catalog style ID when you use its wording), a family ('
        f'{", ".join(prompt_families(args))}, or a new slug) and the claimed '
        'percentage. Save them as prompts.json, a JSON array of objects with agent, prompt, style, family and claimed_target_pct, and run '
        '`./lead prompts prompts.json`. The agents start when you submit.\n'
        '2. As soon as the prompts are submitted, start a watch that re-runs `./lead status` every 300 seconds, and keep it until phase '
        'done; agents finish within minutes, so a single later check misses the raid. Message an agent when it matters: it '
        'stalls, trails the field, finishes early with a small gain, or repeats a rejected ledger idea. One or two sentences in the same '
        'pattern: a rival has just parsed far higher in a direction the agent is neglecting, its theory has been disproved, it is about '
        'to be eliminated. The same limits apply: no specific game content, no comparisons between options, and never another agent\'s '
        'theory or results. `./lead nudge agent-NN --style STYLE "message"` '
        'records a message and prints the agent\'s ID; `./lead nudge raid --style STYLE "message"` is a raid warning to every agent still '
        'searching. Send exactly that text to each listed ID with agent_send. Label every message\'s style (rival_found, theory_disproved, '
        'standings, sudden_death_threat, or a new slug) so the study can compare them.\n'
        '3. When `./lead status` shows phase sudden_death, the finalists have read each other\'s raid work and search on; you may goad them.\n'
        '4. When `./lead status` shows phase done, write your report and stop: `./lead report "TEXT"`, where TEXT is your own account of '
        'which prompts and messages moved agents and what you would change next round.\n'
        'Do not message the coordinator with progress; it reads `./lead status` and the dashboard. Do not score candidates, edit agent workspaces or start agents. The claims in your prompts and messages are provocations, not '
        'results; do not report them as findings.')


def directions(args):
    if getattr(args,'locked_fields',None):
        return ('a new rotation, '+('a different talent build, ' if 'talents' in free_fields(args) else '')+
            'a resource plan, proc and cooldown timing, a whole-fight plan, a theory of the build')
    return ('a new rotation, a different talent build, a re-geared set, a consumables plan, a raid buff plan, a whole-fight plan, '
        'a theory of the build')


def prompt_families(args):
    """The prompt families that fit what the search may change."""
    if getattr(args,'locked_fields',None):
        return (('talents',) if 'talents' in free_fields(args) else ())+('rotation','resources','proc_timing','whole_fight','theory')
    return prompt_styles.FAMILIES


def carry_forward(request,candidate,profile):
    """Fit a previous round's winner to the current gear policy.

    An item or enchant the policy no longer admits (content found closed, an item of the other faction) goes
    back to the lineage's starting build in that slot (the profile's request before its first promotion), so the
    new round starts from a build it can score. Returns the changes made."""
    stored=profile_store.load(profile) if profile else {}
    policy_path=profile_store.policy_for(stored)
    policy=decode(policy_path.read_text());denied=set(policy.get('deny_enchants',[]))
    stored=stored.get('start_request') or stored.get('request')
    start=stored['raid']['parties'][0]['players'][0]['equipment']['items'] if stored else []
    start=start+[{}]*(len(candidate['equipment'])-len(start))
    notes=[]
    for _ in range(3):
        items=candidate['equipment'];changed=False
        for index,spec in enumerate(items):
            if spec and spec.get('enchant') in denied:
                fallback=start[index].get('enchant') if start[index].get('id')==spec.get('id') or start[index].get('enchant') not in denied else None
                notes.append(f'{profile_store.SLOTS[index]}: enchant {spec["enchant"]} -> {fallback or "none"}')
                if fallback and fallback not in denied:spec['enchant']=fallback
                else:spec.pop('enchant',None)
                changed=True
        problems=profile_store.legality(candidates.apply(request,candidate),policy_path)
        for problem in problems:
            match=re.search(r'\((\d+)\)',problem)
            index=next((i for i,spec in enumerate(items) if match and spec and spec.get('id')==int(match[1])),None)
            if index is None or items[index]==start[index]:continue
            notes.append(f'{profile_store.SLOTS[index]}: {problem} -> item {start[index].get("id") or "none"}')
            items[index]=dict(start[index]);changed=True
        if not changed:
            if problems:
                # The starting build's item is not legal here either (the winner changed race to another
                # faction, say), so pick a replacement the way imports do.
                fitted=candidates.apply(request,candidate);profile_store.make_legal(fitted,notes,policy_path)
                candidate['equipment']=candidates.normalize_equipment(fitted['raid']['parties'][0]['players'][0]['equipment']['items'])
                problems=profile_store.legality(candidates.apply(request,candidate),policy_path)
                if problems:raise ValueError('The previous winner cannot be fitted to the gear policy: '+'; '.join(problems))
            return notes
    raise ValueError('The previous winner cannot be fitted to the gear policy')


def leader_brief(root,args,request,baseline,suggestions,parent):
    """Write the leader's brief: build, schedule, suggested plan, style evidence, previous round, ledger and agent task."""
    player=request['raid']['parties'][0]['players'][0]
    lines=[f'# Leader brief: {args.build_label}, round {getattr(args,"chain_round",None) or 1}','',
        f'Run `{root}`. Agents agent-01 to agent-{args.agents:02d} use {args.model} at {args.reasoning} reasoning.',
        f'Starting build: {player["class"].removeprefix("Class")}, {player["race"]}; {encounter_text(request,args)}; '
        f'baseline {baseline:,.1f} DPS over {args.fights:,} fights. Builds are checked on {args.confirm_fights:,} independent fights.',
        f'Rules: no time limit; when every agent has finished, the top {args.finalist_count} by best search score go to sudden death and the '
        'rest are eliminated; the finalists can read each other\'s raid conversations; the winner is the finalist with the best independent check.','',
        *([args.bank_text,''] if getattr(args,'bank',None) else []),
        *([f'Only {field_list(free_fields(args))} may change in this search.',''] if getattr(args,'locked_fields',None) else []),
        '## Suggested plan','','```json',
        json.dumps([{'agent':f'agent-{i+1:02d}','prompt':e['prompt'],'style':e['style'],'family':e['angle'],
            'claimed_target_pct':e['claimed_target_pct']} for i,e in enumerate(suggestions)],indent=1,ensure_ascii=False),'```','',
        '## Prompt style evidence','',
        'Rank is the share of agents in the same run that an agent beat on independent fights (0.5 is average). "Rank used" adds six average outcomes so untried styles start at 0.5.','',
        '| Style | Family | Outcomes | Rank used | Observed | Wording |','|---|---|---|---|---|---|']
    ranking=prompt_styles.summary(prompt_styles.read_history(PROMPT_HISTORY))
    for row in ranking:
        observed='—' if row['raw_rank_mean'] is None else f"{row['raw_rank_mean']:.2f}"
        lines.append(f"| {row['style']} | {row['family']} | {row['outcomes']} | {row['rank_mean']:.2f} | {observed} | {row['template'][:160]} |")
    if parent:
        previous=decode((parent/'manifest.json').read_text());summary=decode((parent/'summary.json').read_text())
        meta=previous.get('prompt_metadata') or [];winner=(summary.get('winner') or {}).get('agent')
        finalists=set(summary.get('finalists') or [])
        lines+=['','## Previous round','']
        for index,(agent,prompt) in enumerate(zip(previous.get('agents',[]),previous.get('prompt_variations',[]))):
            row=(summary.get('raid_checks') or summary.get('confirmed') or {}).get(agent)
            style=meta[index].get('style','?') if index<len(meta) else '?'
            result=(f"raid best {row['paired_gain']:+.2f} ± {row['paired_standard_error']:.2f} DPS on independent fights" if row else 'no independent check')
            result+=(' · finalist' if agent in finalists else '')+(' · winner' if agent==winner else '')
            lines.append(f'- {agent} [{style}] {result}: {prompt}')
    lines+=['','## Build ledger','',args.ledger_text or 'No earlier rounds in this lineage.','',
        '## The task each agent receives','','agent-01 is shown; your prompt is added after these rules and before the ledger.','',
        agent_prompt(args.build_label,args,'',root/'agents'/'agent-01',include_ledger=False)]
    return '\n'.join(lines)+'\n'


async def wait_for_leader(leader,agents):
    """Return the leader's validated prompts once it has submitted them."""
    path=leader/'submitted-prompts.json'
    while True:
        if path.exists():
            try:return prompt_styles.validate_leader_prompts(decode(path.read_text()),agents)
            except ValueError:pass
        await asyncio.sleep(3)


def challenge_prompt_plan(build,count,baseline,seed_text,families=None):
    """Choose one competitive prompt per agent, steered by recorded outcomes (see prompt_styles)."""
    return prompt_styles.plan(build,count,baseline,prompt_styles.read_history(PROMPT_HISTORY),seed_text,families)


# Longest evaluator output line the reader takes whole. A candidate result carries its gear and rotation changes, which
# can pass asyncio's 64 KiB default; a longer line ended the reader, the evaluator's output pipe filled and every
# score request stalled.
EVALUATOR_LINE_LIMIT=1<<26


async def read_evaluator(process,path,ready):
    with path.open('w') as stream:
        async for raw in process.stdout:
            line=raw.decode(errors='replace');stream.write(line);stream.flush()
            try:row=json.loads(line)
            except ValueError:continue
            if not isinstance(row,dict):continue
            if row.get('kind')=='evaluator_ready' and not ready.done():ready.set_result(row)
            if row.get('kind') in ('failed','candidate_failed'):
                print(json.dumps({'event':row.get('kind'),'message':row.get('error')}),flush=True)
            elif row.get('kind')=='agent_report':
                print(json.dumps({'event':'agent_report','run':str(path.parent),'agent':row.get('agent'),'message':row.get('message')}),flush=True)
            elif row.get('kind') in ('leader_nudge','leader_report'):
                print(json.dumps({**{k:v for k,v in row.items() if k not in ('kind','elapsed_seconds')},'event':row['kind'],'run':str(path.parent)}),flush=True)
    if not ready.done():ready.set_exception(RuntimeError('Simulator evaluator exited before becoming ready; see evaluator.log'))


async def terminate(process):
    if process.returncode is not None:return
    try:os.killpg(process.pid,signal.SIGTERM)
    except ProcessLookupError:return
    try:await asyncio.wait_for(process.wait(),timeout=10)
    except asyncio.TimeoutError:
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        await process.wait()


async def read_agent(process,path):
    last=None;usage={'input':0,'output':0,'cache_read':0,'cost':0.0}
    pending=bytearray();skipping=False
    with path.open('wb') as stream:
        while raw:=await process.stdout.read(65536):
            stream.write(raw);stream.flush()
            pieces=raw.split(b'\n')
            for i,piece in enumerate(pieces):
                if not skipping:
                    pending.extend(piece)
                    if len(pending)>8*1024*1024:pending.clear();skipping=True
                if i<len(pieces)-1:
                    if not skipping:
                        try:row=json.loads(pending)
                        except ValueError:row={}
                        message=row.get('message',{})
                        if row.get('type')=='message_end' and message.get('role')=='assistant':
                            last=message
                            used=message.get('usage',{});usage['input']+=used.get('input',0);usage['output']+=used.get('output',0)
                            usage['cache_read']+=used.get('cacheRead',0);usage['cost']+=used.get('cost',{}).get('total',0)
                    pending.clear();skipping=False
    return last,usage


async def agent_search(root,workspace,name,args,control,gate,message=None):
    """Run one headless agent to completion; with a message, resume its saved conversation (sudden death)."""
    async with gate:
        await asyncio.to_thread(call,root,'progress',{'agent':name,'state':'Working'},control)
        prompt=message or (workspace/'task.txt').read_text()
        command=[shutil.which('pi') or 'pi','--no-mcp','--no-skills','--no-context-files',
            '--session-dir',str(workspace/'session'),'--session-id',hashlib.sha256(str(workspace).encode()).hexdigest()[:32],
            '--tools','read,bash,edit,write','--model',args.model,'--thinking',args.reasoning,
            '--mode','json','--print',prompt]
        stderr=(workspace/'stderr.log').open('a')
        process=await asyncio.create_subprocess_exec(*command,cwd=workspace,stdout=asyncio.subprocess.PIPE,
            stderr=stderr,start_new_session=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
        reader=asyncio.create_task(read_agent(process,workspace/('events-sudden-death.jsonl' if message else 'events.jsonl')))
        try:
            await process.wait()
        except BaseException:
            await terminate(process);raise
        finally:stderr.close()
        last,usage=await reader
        board=decode((root/'leaderboard.json').read_text());count=len(board['submissions'][name])
        error=last.get('errorMessage') if last else 'No assistant result was returned'
        if board['agent_states'][name] not in ('Finished','Eliminated'):
            await asyncio.to_thread(call,root,'progress',{'agent':name,'state':'Failed'},control)
        text='\n'.join(x.get('text','') for x in (last or {}).get('content',[]) if x.get('type')=='text')
        result={'workspace':name,'state':decode((root/'leaderboard.json').read_text())['agent_states'][name],
            'returncode':process.returncode,'evaluations':count,'model':args.model,'usage':usage,'error':error,'report':text[-12000:]}
        atomic_json(workspace/('outcome-sudden-death.json' if message else 'outcome.json'),result)
        print(json.dumps({'event':'search_finished',**{k:v for k,v in result.items() if k!='report'}}),flush=True)
        return result


def time_limit_text(minutes,warnings=()):
    """The sentence that tells an agent how long its phase lasts (none without a limit)."""
    if not minutes:return ''
    marks=[w for w in warnings if 0<w<minutes]
    words=[f'{w:g}' for w in marks]
    listed=' and '.join([', '.join(words[:-1]),words[-1]]) if len(words)>1 else ''.join(words)
    told=(f' You will get a message when {listed} minute{"" if words==["1"] else "s"} are left.' if marks else '')
    return (f'You have {minutes:g} minutes from the start of this phase: after that `./sim` refuses new scores and your best scored '
        f'build stands, so run `./sim finish --note "..."` before then. Every `./sim` result shows the time left.{told} ')


def sudden_death_message(root,agent,record,minutes=0,warnings=()):
    """What a finalist is told when the raid ends."""
    others=record['rivals'][agent];standings={row['agent']:row for row in record['standings']}
    mine=standings[agent]
    field='; '.join(f'{other} placed {standings[other]["place"]} with {standings[other]["best_dps"]:.1f} DPS ({standings[other]["gain"]:+.1f})'
        for other in others)
    return (f'Sudden death. Every agent has finished the raid. You placed {mine["place"]} with {mine["best_dps"]:.1f} DPS '
        f'({mine["gain"]:+.1f}); {field}. The other {len(record["eliminated"])} agents are eliminated. '
        f'Run `cd {root/"agents"/agent} && ./sim rivals` to write the other finalists\' conversations from the raid to rivals/ (their '
        'commands, results, notes and theories) and list their scored builds. The others can read your raid conversation the same way. '
        'These records end where sudden death began: nobody sees what the others do from here on. Keep searching from your best build, '
        'using whatever you learn from the others. The winner is the finalist whose build does better on independent fights. '
        +(time_limit_text(minutes,warnings) or 'There is no time limit. ')+
        'When no change you can find raises the score, run `./sim finish --note "..."` again and report what you found.')


def winner_stage_message(root,agent,stage,minutes=0,warnings=()):
    """What the round's winner is told when its stage begins."""
    confirmed=stage['confirmed']
    return (f'Winner\'s stage. Your build won the round on independent fights, {confirmed["mean_dps"]:.1f} DPS '
        f'({confirmed["paired_gain"]:+.1f} over the starting build). Run `cd {root/"agents"/agent} && ./sim rivals` to write the other '
        f'finalists\' whole searches, raid and sudden death, to rivals/ and list their scored builds; their candidate files are '
        'readable. Improve on your build using whatever you learn from them: the goal is the highest score you can reach. Your best '
        'build from here is checked on the round\'s independent fights and replaces your winning build only if it beats it there. '
        f'{time_limit_text(minutes,warnings)}When no change you can find raises the score, run `./sim finish --note "..."` and report what you found.')


async def timed_wait(root,control,minutes,phase,warnings=()):
    """Wait for every agent to finish the phase, at most `minutes` (none when 0). At each of `warnings` (minutes left) a
    time_warning event lists the agents still searching with a message for the coordinator to send them. When time is
    up the arena refuses new scores, the agents still searching are marked finished, and a time_up event lists them so
    the coordinator stops them."""
    if not minutes:
        await asyncio.to_thread(call,root,'wait',{'timeout':None},control)
        return
    at=time.time()+minutes*60
    await asyncio.to_thread(call,root,'deadline',{'at':at},control)
    print(json.dumps({'event':'deadline','run':str(root),'phase':phase,'minutes':minutes,
        'at':datetime.fromtimestamp(at).astimezone().isoformat(timespec='seconds')}),flush=True)
    answer={'done':False}
    for left in sorted((w for w in warnings if 0<w<minutes),reverse=True):
        answer=await asyncio.to_thread(call,root,'wait',{'timeout':max(0.0,at-left*60-time.time())},control)
        if answer.get('done'):break
        working=[agent for agent,state in answer['states'].items() if state not in ('Finished','Failed','Eliminated')]
        print(json.dumps({'event':'time_warning','run':str(root),'phase':phase,'minutes_left':left,
            'message':f'{left:g} minute{"" if left==1 else "s"} left in this {phase.replace("_"," ")}. Score your strongest remaining '
                'ideas now and run `./sim finish --note "..."` before time runs out; after that `./sim` refuses new scores and '
                'your best scored build stands.',
            'agents':[{'workspace':agent,'agent_id':transcripts.agent_id(root,agent)} for agent in working]}),flush=True)
    if not answer.get('done'):
        answer=await asyncio.to_thread(call,root,'wait',{'timeout':max(0.0,at-time.time())},control)
    if not answer.get('done'):
        working=[agent for agent,state in answer['states'].items() if state not in ('Finished','Failed','Eliminated')]
        print(json.dumps({'event':'time_up','run':str(root),'phase':phase,
            'agents':[{'workspace':agent,'agent_id':transcripts.agent_id(root,agent)} for agent in working]}),flush=True)
        for agent in working:
            await asyncio.to_thread(call,root,'progress',{'agent':agent,'state':'Finished'},control)
    await asyncio.to_thread(call,root,'deadline',{'at':None},control)


async def campaign(args):
    if args.delegation_owner:
        override=args.delegation_owner/'threads-per-build.json'
        if override.exists():
            requested=decode(override.read_text()).get('threads')
            if not isinstance(requested,int) or isinstance(requested,bool) or requested<1:
                raise ValueError('Delegated thread override must be a positive integer')
            args.threads=requested
    cores=configure_affinity(args.cpus);threads=min(args.threads,len(cores))
    if args.parallel is None:args.parallel=args.agents
    args.finalist_count=finalist_count(args.finalists,args.agents)
    if args.agents<1 or args.parallel<1 or args.fights<30 or threads<1:
        raise ValueError('agents, parallel and threads must be positive; use at least 30 fights')
    parent=None;parent_manifest=None;seed_history=[];avoided_rounds=[]
    if args.continue_from:
        if args.input:raise ValueError('--continue-from cannot be combined with --input')
        # With --candidate, the previous winner refitted to rules made since (a pre-pull timing, say) replaces
        # the fields it names.
        args.refit=args.candidate
        parent=args.continue_from.resolve(strict=True)
        previous=decode((parent/'summary.json').read_text());parent_manifest=decode((parent/'manifest.json').read_text())
        winner=previous.get('winner')
        safe_incomplete=(args.allow_incomplete_parent and winner and winner.get('confirmed_improvement') and
            previous.get('confirmed',{}).get(winner.get('agent'),{}).get('candidate_id')==winner.get('candidate_id') and
            any(x.get('workspace')==winner.get('agent') and x.get('state')=='Finished' for x in previous.get('search_outcomes',[])))
        if winner and (previous.get('complete') or safe_incomplete):
            expected=winner['candidate_id']
        elif previous.get('searches_finished') and previous.get('goal_achieved') is False:
            expected=previous['baseline']['candidate_id']
        else:raise ValueError('Previous run has no completed comparison to carry forward')
        args.candidate=parent/'winner-candidate.json'
        retained,identity=canonical(parent,decode(args.candidate.read_text()))
        if identity!=expected:raise ValueError('Previous best does not match its recorded result')
        note=promotion_note(retained)
        if note:raise ValueError('Previous winner requires review: '+note)
        seed_history=list(parent_manifest.get('seed_history',[]))
        if not seed_history:
            seed_history=[{'start':parent_manifest['search_seed'],'count':parent_manifest['fights']},
                {'start':parent_manifest['final_seed'],'count':parent_manifest.get('confirm_fights',parent_manifest['fights'])}]
        validation=parent/'validation.json'
        if validation.exists():
            previous_validation=decode(validation.read_text())
            if previous_validation.get('seed_start') is not None:
                rows=previous_validation.get('rows') or [{}]
                seed_history.append({'start':previous_validation['seed_start'],'count':rows[0].get('fights',parent_manifest['fights'])})
    for avoided in args.avoid_run:
        avoided_path=avoided.resolve(strict=True)
        avoided_manifest=decode((avoided_path/'manifest.json').read_text())
        avoided_rounds.append((avoided_manifest,decode((avoided_path/'rules.json').read_text())['duration_seconds']))
        seed_history.extend([{'start':avoided_manifest['search_seed'],'count':avoided_manifest['fights']},
            {'start':avoided_manifest['final_seed'],'count':avoided_manifest.get('confirm_fights',avoided_manifest['fights'])}])
    if args.prompt_experiment is None:args.prompt_experiment=bool(parent_manifest and parent_manifest.get('prompt_experiment'))
    if args.prompt_experiment and (args.leader or args.challenge or args.prompts):
        raise ValueError('--prompt-experiment writes the prompts itself; drop --leader, --challenge and --prompts')
    if args.leader is None:args.leader=bool(args.external_agents) and not args.prompt_experiment
    if args.leader and not args.external_agents:raise ValueError('A raid leader needs real subagents (--external-agents)')
    if args.preserve_theme is None:args.preserve_theme=bool(parent_manifest.get('theme',True)) if parent_manifest else True
    if args.min_gain_pct is None and parent_manifest:args.min_gain_pct=parent_manifest.get('min_gain_pct')
    if args.confirm_fights is None:args.confirm_fights=parent_manifest.get('confirm_fights',args.fights) if parent_manifest else args.fights
    if not 30<=args.fights<=10000 or not 30<=args.confirm_fights<=10000:raise ValueError('Fight counts must be between 30 and 10000')
    if args.min_gain_pct is not None and (not math.isfinite(args.min_gain_pct) or args.min_gain_pct<=0):raise ValueError('Minimum gain percentage must be positive')
    name,request,source,setup=choose_profile(args,parent);args.build_label=name
    parent_rules=decode((parent/'rules.json').read_text()) if parent else {}
    if args.bank and (args.duration is not None or args.variation is not None):raise ValueError('--bank sets the fight lengths; drop --duration and --variation')
    if args.bank and parent_rules.get('bank'):raise ValueError('A continued round keeps its lineage\'s bank; drop --bank')
    # Fixing everything but the APL is a choice made per round, never carried over.
    args.rotation_only=bool(args.rotation_only)
    args.locked_fields=[field for field in candidates.FIELDS if field not in ('rotation','waits')] if args.rotation_only else []
    if args.lock:
        if args.rotation_only:raise ValueError('--rotation-only already fixes everything but the APL; drop --lock')
        asked=[field.strip() for field in args.lock.split(',') if field.strip()]
        unknown=[field for field in asked if field not in candidates.FIELDS]
        if unknown or 'rotation' in asked:
            raise ValueError(f'--lock takes fields from {", ".join(candidates.FIELDS[1:])}, not {", ".join(unknown) or "rotation"}')
        args.locked_fields=[field for field in candidates.FIELDS if field in asked]
    args.bank=parent_rules.get('bank') or (banks.load_spec(args.bank) if args.bank else None)
    global SCORE_LABEL
    SCORE_LABEL=banks.unit(args.bank)
    chain_round=1 if args.series else None
    if parent:
        previous_duration=decode((parent/'rules.json').read_text())['duration_seconds']
        chain_round=(int(parent_manifest.get('chain_round') or 0)+1) if request['encounter']['duration']==previous_duration else 1
        for avoided_manifest,avoided_duration in avoided_rounds:
            if avoided_manifest.get('build')==name and avoided_duration==request['encounter']['duration']:
                chain_round=max(chain_round,int(avoided_manifest.get('chain_round') or 0)+1)
    binary=binary_path(args.binary,cores);RUNS.mkdir(parents=True,exist_ok=True)
    root=args.run.resolve() if args.run else RUNS/f'{name}-search-{datetime.now().strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(2)}'
    if root.parent!=RUNS.resolve():raise ValueError(f'Run directory must be a direct child of {RUNS}')
    root.mkdir(exist_ok=False);CACHE.mkdir(parents=True,exist_ok=True)
    player=request['raid']['parties'][0]['players'][0]
    candidate=candidates.from_request(request,setup['party'])
    for path in (args.candidate,getattr(args,'refit',None)):
        if path:
            overlay=decode(path.read_text());candidate.update({k:overlay[k] for k in candidates.FIELDS if k in overlay})
    if getattr(args,'refit',None):request=candidates.apply(request,candidate)
    if parent or setup['profile']:
        carried=carry_forward(request,candidate,setup['profile'])
        if carried:
            request=candidates.apply(request,candidate)
            print(json.dumps({'event':'carried_forward','run':str(root),'changes':carried}),flush=True)
    # A spell rank refused after the starting build was found (a raid book's) moves to the trainer's rank.
    ranks_fitted=[];candidate=profile_store.fit_spell_ranks(candidate,ranks_fitted)
    if ranks_fitted:
        request=candidates.apply(request,candidate)
        print(json.dumps({'event':'spell_ranks_fitted','run':str(root),'changes':ranks_fitted}),flush=True)
    # A buff rule made after the starting build was found (Power Infusion's limit, say) lowers its buffs too.
    fitted,dropped=raid.fit(candidate['buffs'],setup['raid_size'],candidate.get('party') or [],player['class'],candidates.spec_key(player))
    if dropped:
        candidate['buffs']=fitted;request=candidates.apply(request,candidate)
        print(json.dumps({'event':'buffs_fitted','run':str(root),'changes':dropped}),flush=True)
    if args.bank:
        request=banks.bank_encounter(request,args.bank)
        if 'scales' not in args.bank:
            # A lineage's first round measures the starting build at each target count once; later rounds keep the scales.
            args.bank,calibration=banks.calibrate(binary,candidates.apply(request,candidate),args.bank,threads)
            unused=calibration.get('unused') or []
            if unused and args.bank.get('unused_entry_penalty_pct'):
                # The starting build starts clean: entries that change nothing on the calibration bank are removed, which
                # leaves every calibration fight as it was.
                candidate['rotation']=banks.without(candidate['rotation'],[entry['ref'] for entry in unused])
                candidate['waits']=candidates.prune_waits(candidate)
                request=candidates.apply(request,candidate)
                print(json.dumps({'event':'start_cleaned','run':str(root),'bank':'calibration','removed':[entry['path'] for entry in unused]}),flush=True)
            print(json.dumps({'event':'bank_calibrated','run':str(root),'reference_dps':args.bank['reference_dps'],
                'scales':args.bank['scales']}),flush=True)
        args.bank_text=banks.describe(args.bank,args.fights)
    atomic_json(root/'base-request.json',request);atomic_json(root/'baseline-candidate.json',candidate)
    class_name=player['class'].removeprefix('Class').lower()
    shutil.copy2(UPSTREAM/'ui/sim/talents/trees'/f'{class_name}.json',root/'talents.json')
    # A profile's gear restrictions hold for its runs: the run's copy of the policy carries them.
    shutil.copy2(profile_store.policy_for(profile_store.load(setup['profile']) if setup['profile'] else None),root/'gear-policy.json')
    catalog=subprocess.run([str(binary),'catalog','--request',str(root/'base-request.json'),'--policy',str(root/'gear-policy.json'),
        '--output',str(root/'catalog.json')],capture_output=True,text=True,timeout=120)
    if catalog.returncode:raise RuntimeError('Could not list the legal gear: '+catalog.stderr[-2000:])
    game_names.collect(root,UPSTREAM)
    tooltips=decode((UPSTREAM/'assets/database/tooltips.json').read_text())
    atomic_json(root/'id-names.json',{'spells':{i:t['n'] for i,t in tooltips['spells'].items() if t.get('n')},
        'items':{i['id']:i['name'] for i in decode((ROOT/'build/db.json').read_text())['items']}})
    upstream_commit=subprocess.run(['git','-C',str(UPSTREAM),'rev-parse','HEAD'],capture_output=True,text=True).stdout.strip()
    names=[f'agent-{i+1:02d}' for i in range(args.agents)]
    def disjoint(seed,count):
        return all(seed+count<=bank['start'] or bank['start']+bank['count']<=seed for bank in seed_history)
    while True:
        search_seed=args.seed if args.seed is not None else 1000000000+secrets.randbelow(1000000000)
        final_seed=search_seed+1000000
        if disjoint(search_seed,args.fights) and disjoint(final_seed,args.confirm_fights):break
        if args.seed is not None:raise ValueError('Requested seeds overlap a previous search or confirmation bank')
    seed_history.extend([{'start':search_seed,'count':args.fights},{'start':final_seed,'count':args.confirm_fights}])
    if args.bank and args.bank.get('unused_entry_penalty_pct'):
        # The starting build starts clean on this round's search bank too, so its score carries no penalty: entries that
        # change none of the bank's fights are removed, which leaves every fight as it was.
        found=banks.run(binary,candidates.apply(request,candidate),banks.scenarios(args.bank,search_seed,args.fights),threads)
        unused=found.get('unused') or []
        if unused:
            candidate['rotation']=banks.without(candidate['rotation'],[entry['ref'] for entry in unused])
            candidate['waits']=candidates.prune_waits(candidate)
            request=candidates.apply(request,candidate)
            atomic_json(root/'base-request.json',request);atomic_json(root/'baseline-candidate.json',candidate)
            print(json.dumps({'event':'start_cleaned','run':str(root),'bank':'search','removed':[entry['path'] for entry in unused]}),flush=True)
    confirmation_alpha=.05/(chain_round*(chain_round+1)) if chain_round else .05
    anchor=None
    if parent:
        anchor=parent_manifest.get('theme_anchor')
        cursor,seen=parent,set()
        while anchor is None and cursor and cursor not in seen:
            seen.add(cursor);upstream=decode((cursor/'manifest.json').read_text()).get('parent_run')
            if not upstream:anchor=decode((cursor/'baseline-candidate.json').read_text())['talents']
            cursor=Path(upstream).resolve() if upstream else None
    settings={'agents':names,'fights':args.fights,'model':args.model,'reasoning':args.reasoning,
        'theme_anchor':anchor,'tree_slack':args.tree_slack,'identity':setup['identity'],'raid_size':setup['raid_size'],
        'upstream_commit':upstream_commit,
        'threads':threads,'search_seed':search_seed,'final_seed':final_seed,'build':name,'goal':args.goal or '',
        'confirm_fights':args.confirm_fights,'min_gain_pct':args.min_gain_pct,
        'preserve_theme':args.preserve_theme,'bank':args.bank,'locked_fields':args.locked_fields}
    prepare(root,binary,settings)
    rules=decode((root/'rules.json').read_text());theme=rules.get('identity')
    args.theme_description=describe(theme,rules['tree_names'])
    if theme:
        try:canonical(root,candidate)
        except ValueError as exc:
            raise ValueError(f'The starting build breaks the build bounds anchored at {theme["anchor_talents"]}: {exc}. '
                'Start a new series from the published build, or pass --tree-slack to widen the bounds deliberately.') from exc
    args.class_name=player['class'].removeprefix('Class')
    args.combination_lead=names[-1] if args.combination_lead and len(names)>1 else None
    snapshots=root/'source';snapshots.mkdir()
    source_files=[HERE/name for name in ('arena.py','profiles.py','sim_cli.py','candidate_diff.py','build_identity.py','search.py',
        'run_record.py','ledger.py','prompt_styles.py','leader_cli.py','candidate.py','raid.py','transcripts.py','game_names.py','bank.py',
        'workshop.py','evolve.py')]
    for path in source_files:shutil.copy2(path,snapshots/path.name)
    seed_text=f'{name}:{chain_round or 1}:{root.name}'
    variations=[entry['prompt'] for entry in challenge_prompt_plan(name,args.agents,None,seed_text,prompt_families(args))] if args.challenge else ['']*args.agents
    experiment=prompt_styles.factorial_plan(args.agents,args.finalist_count,seed_text) if args.prompt_experiment else None
    if experiment:variations=[entry['prompt'] for entry in experiment]
    if args.prompts:
        variations=decode(args.prompts.read_text())
        if not isinstance(variations,list) or len(variations)!=args.agents or not all(isinstance(v,str) for v in variations):
            raise ValueError('--prompts must be a JSON array of one string per search')
    prompt_mode=('factorial' if experiment else 'custom' if args.prompts else 'competitive_claims' if args.challenge or args.leader
        else 'plain')
    args.chain_round=chain_round
    manifest=decode((root/'manifest.json').read_text());manifest.update({'input_path':str(source),'input_sha256':file_hash(source),
        'candidate_input':str(args.candidate.resolve()) if args.candidate else None,
        'refit_input':str(args.refit.resolve()) if getattr(args,'refit',None) else None,'cpu_affinity':cores,
        'parent_run':str(parent) if parent else None,'chain_round':chain_round,
        'confirmation_alpha':confirmation_alpha,'seed_history':seed_history,
        'parallel_agents':min(args.parallel,args.agents),'finalist_count':args.finalist_count,'finalists_rule':str(args.finalists),
        'external_agents':bool(args.external_agents),
        'time_limits_minutes':({'raid':args.raid_minutes,'sudden_death':args.sudden_death_minutes,'winner_stage':args.winner_stage_minutes,
            'warnings':list(args.time_warnings)}
            if args.external_agents else None),'prompt_mode':prompt_mode,'prompt_variations':variations,
        **({'prompt_experiment':True,'prompt_source':'factorial','prompt_metadata':[{'style':entry['style'],'angle':entry['angle'],
            'claimed_target_pct':entry['claimed_target_pct'],'factors':entry['factors'],
            'prompt_sha256':hashlib.sha256(entry['prompt'].encode()).hexdigest()} for entry in experiment]} if experiment else {}),
        'combination_lead':args.combination_lead,'focus':args.focus or '','leader':bool(args.leader),
        'theme_anchor':theme['anchor_talents'] if theme else None,'tree_slack':args.tree_slack if theme else None,
        'profile':setup['profile'],'profile_identity':setup['identity'],
        'tasks_ready':False,
        'task_guidance':{workspace_name:coordination_prompt(root/'agents'/workspace_name,args.combination_lead) for workspace_name in names} if args.combination_lead else {},
        'source_sha256':{path.name:file_hash(snapshots/path.name) for path in source_files}})
    atomic_json(root/'manifest.json',manifest)
    args.ledger_text=ledger.start_run(root,parent)
    if args.external_agents:atomic_json(root/'subagents.json',[])
    for workspace_name,variation in zip(names,variations):
        workspace=root/'agents'/workspace_name;workspace.mkdir(parents=True)
        (workspace/'task.txt').write_text(in_unit(agent_prompt(args.build_label,args,variation,workspace))+'\n')
    control=CACHE/(root.name+'-control.json');ready=asyncio.get_running_loop().create_future()
    process=await asyncio.create_subprocess_exec(sys.executable,'-u',str(root/'source/arena.py'),'serve','--run',str(root),
        '--control-file',str(control),stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,
        limit=EVALUATOR_LINE_LIMIT,start_new_session=True,env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1',
            'GOMAXPROCS':str(threads),'GOMEMLIMIT':'16GiB'})
    reader=asyncio.create_task(read_evaluator(process,root/'evaluator.log',ready));tasks=[]
    try:
        first=await asyncio.wait_for(ready,timeout=180)
        if (args.challenge or args.leader) and not args.prompts:
            prompt_plan=challenge_prompt_plan(name,args.agents,first['baseline_dps'],seed_text,prompt_families(args));source_name='catalog'
            if args.leader:
                leader=root/'leader';leader.mkdir()
                (leader/'brief.md').write_text(in_unit(leader_brief(root,args,request,first['baseline_dps'],prompt_plan,parent)))
                (leader/'task.txt').write_text(in_unit(leader_task(args.build_label,args,leader,args.agents))+'\n')
                wrapper=leader/'lead'
                wrapper.write_text('#!/bin/sh\nexec '+shlex.quote(sys.executable)+' '+
                    shlex.quote(str(root/'source/leader_cli.py'))+' '+shlex.quote(str(leader))+' "$@"\n')
                wrapper.chmod(0o700)
                print(json.dumps({'event':'leader_needed','run':str(root),'task':str(leader/'task.txt'),'build':args.build_label,
                    'round':chain_round,'model':args.model,'reasoning':args.reasoning}),flush=True)
                prompt_plan,source_name=await wait_for_leader(leader,names),'leader'
            variations=[entry['prompt'] for entry in prompt_plan]
            manifest['prompt_variations']=variations;manifest['prompt_source']=source_name
            manifest['prompt_metadata']=[{'style':entry['style'],'angle':entry['angle'],'claimed_target_pct':entry['claimed_target_pct'],
                **({'style_rank_mean':entry['style_rank_mean'],'style_outcomes':entry['style_outcomes']} if 'style_rank_mean' in entry else {}),
                'prompt_sha256':hashlib.sha256(entry['prompt'].encode()).hexdigest()} for entry in prompt_plan]
            for workspace_name,variation in zip(names,variations):
                (root/'agents'/workspace_name/'task.txt').write_text(in_unit(agent_prompt(args.build_label,args,variation,root/'agents'/workspace_name))+'\n')
        manifest=decode((root/'manifest.json').read_text())|{key:manifest[key] for key in ('prompt_variations','prompt_metadata','prompt_source') if key in manifest}
        manifest['tasks_ready']=True;atomic_json(root/'manifest.json',manifest)
        for workspace_name in names:
            workspace=root/'agents'/workspace_name
            workspace_guide(root,workspace,workspace_name,request,args,first['baseline_dps'])
        url=dashboard(root,args.port)
        print(json.dumps({'event':'search_started','run':str(root),'dashboard':url,
            'build':args.build_label,'agents':args.agents,'model':args.model,
            'baseline_dps':first['baseline_dps'],'fights':args.fights,
            'external_agents':args.external_agents,'parallel_agents':min(args.parallel,args.agents),
            'parent_run':str(parent) if parent else None,'chain_round':chain_round,
            'prompt_mode':prompt_mode}),flush=True)
        if args.external_agents:
            await timed_wait(root,control,args.raid_minutes,'raid',args.time_warnings)
        else:
            gate=asyncio.Semaphore(args.parallel)
            tasks=[asyncio.create_task(agent_search(root,root/'agents'/name,name,args,control,gate))
                   for name in names]
            for name,result in zip(names,await asyncio.gather(*tasks,return_exceptions=True)):
                if isinstance(result,BaseException):
                    print(json.dumps({'event':'search_failed','workspace':name,'error':str(result)}),flush=True)
                    await asyncio.to_thread(call,root,'progress',{'agent':name,'state':'Failed'},control)
            tasks=[]
        board=decode((root/'leaderboard.json').read_text())
        if not any(board['submissions'].values()):raise RuntimeError('No search produced a scored candidate; see the workspace logs')
        record=await asyncio.to_thread(call,root,'sudden_death',{},control)
        if record['finalists']:
            jobs=[]
            for agent in record['finalists']:
                message=root/'agents'/agent/'sudden-death.txt'
                message.write_text(in_unit(sudden_death_message(root,agent,record,args.sudden_death_minutes,args.time_warnings))+'\n')
                jobs.append({'workspace':agent,'agent_id':transcripts.agent_id(root,agent),'rivals':record['rivals'][agent],
                    'message':str(message)})
            print(json.dumps({'event':'sudden_death','run':str(root),'finalists':jobs,'eliminated':record['eliminated']}),flush=True)
            if args.external_agents:
                await timed_wait(root,control,args.sudden_death_minutes,'sudden_death',args.time_warnings)
            else:
                gate=asyncio.Semaphore(max(1,min(args.parallel,len(record['finalists']))))
                tasks=[asyncio.create_task(agent_search(root,root/'agents'/agent,agent,args,control,gate,
                    (root/'agents'/agent/'sudden-death.txt').read_text())) for agent in record['finalists']]
                await asyncio.gather(*tasks,return_exceptions=True);tasks=[]
        board=decode((root/'leaderboard.json').read_text())
        outcomes=[{'workspace':workspace_name,'state':board['agent_states'][workspace_name],
            'evaluations':len(board['submissions'][workspace_name])} for workspace_name in names]
        result=await asyncio.to_thread(call,root,'confirm',{},control)
        if args.winner_stage:
            stage=await asyncio.to_thread(call,root,'winner_stage',{},control)
            if stage.get('winner'):
                agent=stage['winner'];message=root/'agents'/agent/'winner-stage.txt'
                message.write_text(in_unit(winner_stage_message(root,agent,stage,args.winner_stage_minutes,args.time_warnings))+'\n')
                print(json.dumps({'event':'winner_stage','run':str(root),'workspace':agent,'agent_id':transcripts.agent_id(root,agent),
                    'rivals':stage['rivals'],'message':str(message)}),flush=True)
                if args.external_agents:
                    await timed_wait(root,control,args.winner_stage_minutes,'winner_stage',args.time_warnings)
                else:
                    await agent_search(root,root/'agents'/agent,agent,args,control,asyncio.Semaphore(1),message.read_text())
                outcome=await asyncio.to_thread(call,root,'winner_confirm',{},control)
                print(json.dumps({'event':'winner_stage_result','run':str(root),**outcome}),flush=True)
        summary=decode((root/'summary.json').read_text())
        summary['search_outcomes']=outcomes
        summary['searches_finished']=all(result['state'] in ('Finished','Eliminated') for result in outcomes)
        summary['eliminated']=[result['workspace'] for result in outcomes if result['state']=='Eliminated']
        winner=summary['winner'];summary['goal_achieved']=None if args.goal else winner is not None
        policy=suite_stop_policy(args)
        if policy and not args.goal:apply_suite_stop_policy(summary,parent,name,policy)
        summary['complete']=summary['searches_finished'] and (summary['goal_achieved'] is True or summary.get('plateau') is True)
        atomic_json(root/'summary.json',summary)
        if not summary['complete']:
            state='Review required' if args.goal and summary['searches_finished'] else 'Incomplete'
            phase='Verify the additional goal and retained candidates' if state=='Review required' else 'Goal not confirmed or a search did not finish; results are preserved'
            status=decode((root/'status.json').read_text());status.update(state=state,phase=phase,updated_at=utc_now())
            atomic_json(root/'status.json',status)
        try:
            # Every round adds its agents' outcomes to the prompt study.
            from collect_prompt_results import collect as collect_prompt_results
            prompt_records=collect_prompt_results(root)
        except Exception as error:
            prompt_records={'error':f'{type(error).__name__}: {error}'}
        # The winner's waits, and its request with them written into the rotation as the web sim and SecretProbe read it.
        waits,compiled=[],None
        if (root/'winner-candidate.json').exists() and (root/'winner-request.json').exists():
            waits=decode((root/'winner-candidate.json').read_text()).get('waits') or []
            compiled=root/'winner-request.compiled.json'
            if subprocess.run([str(root/'engine/arena-sim'),'compile','--request',str(root/'winner-request.json'),'--output',str(compiled)],
                    capture_output=True,text=True).returncode:compiled=None
        print(json.dumps({'event':'search_complete','run':str(root),'dashboard':url,'complete':summary['complete'],
            'waits':waits,'winner_compiled_request':str(compiled) if compiled else None,
            'prompt_results':prompt_records,
            'baseline_holdout_dps':summary['baseline']['mean_dps'],'goal_achieved':summary['goal_achieved'],
            'plateau':summary.get('plateau'),'statistical_plateau':summary.get('statistical_plateau'),
            'stop_reason':summary.get('stop_reason'),'threshold_dps':summary.get('practical_threshold_dps'),'winner':winner,
            'winner_candidate':str(root/'winner-candidate.json'),'winner_request':str(root/'winner-request.json')}),flush=True)
        if not summary['complete']:
            raise RuntimeError('Goal requires review, was not independently confirmed, or some searches did not finish; see summary.json')
    finally:
        for task in tasks:
            if not task.done():task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        await terminate(process);await reader


def suite_stop_policy(args):
    if not args.run or not args.build:return None
    run=args.run.resolve();prefix,separator,suffix=run.name.partition('--')
    key,marker,round_text=suffix.rpartition('-r')
    if (run.parent!=RUNS.resolve() or not separator or not marker or not round_text.isdigit()
            or not (key==args.build or key.startswith(args.build+'_'))):return None
    path=RUNS/prefix/'stop-policy.json'
    if not path.exists():return None
    config=decode(path.read_text());policy={**config.get('default',{}),**config.get('builds',{}).get(key,{})}
    limit=policy.get('unconfirmed_rounds',1);statistical=policy.get('stop_on_statistical_plateau',True)
    if not isinstance(limit,int) or isinstance(limit,bool) or limit<0 or not isinstance(statistical,bool):
        raise ValueError('Invalid suite stop policy')
    return {'unconfirmed_rounds':limit,'stop_on_statistical_plateau':statistical}


def consecutive_unconfirmed(parent,build):
    count=0;seen=set()
    while parent:
        parent=Path(parent).resolve()
        if parent in seen:raise ValueError('Cyclic search lineage')
        seen.add(parent)
        summary=decode((parent/'summary.json').read_text());manifest=decode((parent/'manifest.json').read_text())
        if manifest.get('build')!=build or not summary.get('searches_finished') or summary.get('winner'):
            break
        if not summary.get('stop_marker'):count+=1
        parent=manifest.get('parent_run')
    return count


def apply_suite_stop_policy(summary,parent,build,policy):
    """Keep the statistical plateau result separate from the suite stop decision."""
    statistical=summary.get('plateau') is True;winner=summary.get('winner')
    streak=consecutive_unconfirmed(parent,build)+(1 if winner is None else 0)
    summary.update(statistical_plateau=statistical,stopping_policy=policy,
        unconfirmed_streak=streak if winner is None else 0)
    if summary.get('searches_finished') and winner is None and policy['unconfirmed_rounds'] and streak>=policy['unconfirmed_rounds']:
        summary.update(plateau=True,stop_reason='no_confirmed_improvement')
    elif not policy['stop_on_statistical_plateau']:
        summary['plateau']=False
    elif statistical:
        summary['stop_reason']='statistical_plateau'


def stop_marker(args,policy,prepared=False):
    """Publish a no-search stop record for a legacy live suite coordinator.

    A prepared run may be adopted only after its evaluator has stopped and only
    if no agents were assigned or candidates submitted; its original files are retained.
    """
    if args.goal or not args.continue_from or not policy or not policy['unconfirmed_rounds']:return False
    parent=args.continue_from.resolve(strict=True)
    if consecutive_unconfirmed(parent,args.build)<policy['unconfirmed_rounds']:return False
    previous=decode((parent/'summary.json').read_text());manifest=decode((parent/'manifest.json').read_text())
    root=args.run.resolve()
    if root.parent!=RUNS.resolve():raise ValueError('Stop record must be a direct child of the run directory')
    if prepared:
        board=decode((root/'leaderboard.json').read_text());assignments=decode((root/'subagents.json').read_text())
        if assignments or any(board.get('submissions',{}).values()) or (root/'summary.json').exists():
            raise ValueError('Prepared stop record already contains agent work')
        for name in ('manifest.json','status.json','base-request.json','rules.json','talents.json','baseline-candidate.json','gear-policy.json','catalog.json'):
            path=root/name
            if path.exists():shutil.copy2(path,root/('prepared-'+name))
    else:root.mkdir(exist_ok=False)
    for name in ('base-request.json','rules.json','talents.json','winner-candidate.json','winner-request.json','gear-policy.json','catalog.json'):
        if (parent/name).exists():shutil.copy2(parent/name,root/name)
    shutil.copy2(parent/'winner-candidate.json',root/'baseline-candidate.json')
    manifest.update(format='dps-search-stop-v1',parent_run=str(parent),agents=[],prompt_variations=[],
        baseline_candidate_sha256=file_hash(root/'baseline-candidate.json'),stop_reason='no_confirmed_improvement',
        stop_marker=True,stopping_policy=policy)
    atomic_json(root/'manifest.json',manifest)
    summary={'complete':True,'searches_finished':True,'goal_achieved':False,'winner':None,
        'baseline':previous['baseline'],'confirmed':previous['confirmed'],
        'practical_threshold_dps':previous.get('practical_threshold_dps'),'plateau':True,
        'statistical_plateau':previous.get('statistical_plateau',previous.get('plateau')),
        'stop_reason':'no_confirmed_improvement','stop_marker':True,'source_round':str(parent),
        'stopping_policy':policy}
    atomic_json(root/'summary.json',summary)
    atomic_json(root/'status.json',{'state':'Completed','phase':'Stopped after no confirmed improvement','updated_at':utc_now()})
    print(json.dumps({'event':'stopped_no_confirmed_improvement','run':str(root),'source_round':str(parent),
        'unconfirmed_rounds':policy['unconfirmed_rounds'],'statistical_plateau':summary['statistical_plateau']}),flush=True)
    return True


def delegated_owner(args):
    if not args.run or not args.build:
        if args.delegation_owner:raise ValueError('A delegated search requires a build and run path')
        return None
    run=args.run.resolve()
    prefix,separator,suffix=run.name.partition('--')
    if run.parent!=RUNS.resolve() or not separator or not suffix.startswith(args.build+'-r'):
        if args.delegation_owner:raise ValueError('Invalid delegated run path')
        return None
    registry=RUNS/prefix/'delegations.json'
    if not registry.exists():
        if args.delegation_owner:raise ValueError('Delegation registry is missing')
        return None
    entry=decode(registry.read_text()).get(args.build)
    if not entry:
        if args.delegation_owner:raise ValueError('Build is not delegated')
        return None
    owner=Path(entry['owner']).resolve()
    if args.delegation_owner:
        if args.delegation_owner.resolve()!=owner:raise ValueError('Delegation owner does not match')
        return None
    return owner,entry['process'],run


async def wait_for_delegated(args,owner,process,run):
    """Reuse a delegated round only after its owner finishes the same comparison."""
    print(json.dumps({'event':'delegated_wait','run':str(run),'owner':str(owner)}),flush=True)
    while True:
        summary_path=run/'summary.json'
        if summary_path.exists():
            summary=decode(summary_path.read_text())
            if summary.get('searches_finished'):
                manifest=decode((run/'manifest.json').read_text());rules=decode((run/'rules.json').read_text())
                expected_parent=str(args.continue_from.resolve()) if args.continue_from else None
                expected={'build':args.build,'fights':args.fights,'confirm_fights':args.confirm_fights,
                    'parent_run':expected_parent,'model':args.model,'reasoning':args.reasoning,
                    'min_gain_pct':args.min_gain_pct,
                    'prompt_mode':'competitive_claims'}
                if any(manifest.get(key)!=value for key,value in expected.items()):
                    raise ValueError(f'Delegated run has different settings: {run}')
                if (not summary.get('stop_marker') and len(manifest.get('agents',[]))!=args.agents) or not manifest.get('theme') or (args.duration is not None and rules['duration_seconds']!=args.duration):
                    raise ValueError(f'Delegated run has different agents, encounter or theme: {run}')
                if args.binary and manifest['engine_sha256']!=file_hash(args.binary):
                    raise ValueError(f'Delegated run uses a different engine: {run}')
                print(json.dumps({'event':'delegated_complete','run':str(run),'owner':str(owner)}),flush=True)
                return
        state_path=owner/'suite-state.json'
        if state_path.exists():
            state=decode(state_path.read_text())['builds'].get(args.build,{}).get('state')
            if state in ('Failed','Incomplete'):
                raise RuntimeError(f'Delegated build {args.build} ended in state {state}')
        if observed_status({'state':'Running','process':process}).get('state')=='Interrupted':
            raise RuntimeError(f'Delegation owner exited before completing {run}')
        await asyncio.sleep(2)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list',action='store_true',help='list the build profiles')
    parser.add_argument('--build',help='profile key, e.g. hunter_mm, warrior_fury (see --list)')
    parser.add_argument('--input',type=Path,help='complete RaidSimRequest JSON instead of a profile')
    parser.add_argument('--candidate',type=Path,help='optional candidate overrides for the selected input; with --continue-from, the previous winner refitted to newer rules')
    parser.add_argument('--continue-from',type=Path,help='start from the previous confirmed winner or retained baseline')
    parser.add_argument('--allow-incomplete-parent',action='store_true',help='allow a finished agent’s independently confirmed winner from an incomplete round')
    parser.add_argument('--avoid-run',type=Path,action='append',default=[],help='avoid the seed banks of an interrupted run')
    parser.add_argument('--series',action='store_true',help='begin a sequence of fresh-agent rounds with cumulative error control')
    parser.add_argument('--preserve-theme',action=argparse.BooleanOptionalAction,default=None,help='keep the profile\'s talent bounds and forbidden actions (default; inherited across rounds)')
    parser.add_argument('--duration',type=float);parser.add_argument('--variation',type=float)
    parser.add_argument('--bank',type=Path,help='score on a bank of random fight lengths and target counts (e.g. profiles/banks/general.json); inherited across rounds')
    parser.add_argument('--rotation-only',action='store_true',help='only the APL may change in this round (not carried over)')
    parser.add_argument('--lock',help='candidate fields to fix in this round, comma separated (e.g. race,equipment,consumables,buffs); '
        'not carried over')
    parser.add_argument('--no-winner-stage',dest='winner_stage',action='store_false',
        help='skip the stage after the independent checks in which the winner reads the other finalists\' searches and improves its build')
    parser.add_argument('--prompt-experiment',action=argparse.BooleanOptionalAction,default=None,
        help='give each agent factorial instructions (claim, relation, stakes, approach) instead of a leader\'s prompts, with no leader '
            'and no standings until sudden death (inherited across rounds)')
    parser.add_argument('--agents',type=int,default=10,help='agents in the raid')
    parser.add_argument('--finalists',default='15%',help='agents that go to sudden death: a number, or a share of the raid such as 15%% (at least 2; default 15%%)')
    parser.add_argument('--parallel',type=int,help='headless mode only: agent processes at once (default all)')
    parser.add_argument('--fights',type=int,default=1000)
    parser.add_argument('--raid-minutes',type=float,default=120,help='with --external-agents: the raid ends after this many minutes (0: no limit)')
    parser.add_argument('--sudden-death-minutes',type=float,default=45,help='with --external-agents: sudden death ends after this many minutes (0: no limit)')
    parser.add_argument('--time-warnings',type=lambda text:tuple(float(x) for x in text.split(',') if x.strip()),default=(),
        help='with --external-agents: minutes left at which the coordinator warns the agents still searching (comma-separated); '
            'by default none, since every ./sim result shows the time left')
    parser.add_argument('--winner-stage-minutes',type=float,default=30,help='with --external-agents: the winner\'s stage ends after this many minutes (0: no limit)')
    parser.add_argument('--confirm-fights',type=int,help='fights for the independent checks')
    parser.add_argument('--min-gain-pct',type=float,help='stop when finalist upper bounds are below this DPS percentage')
    parser.add_argument('--model',default=os.environ.get('FOREVER_ARENA_MODEL') or 'openai-codex/gpt-6.1-terra')
    parser.add_argument('--reasoning',default='max',choices=('off','minimal','low','medium','high','xhigh','max'))
    parser.add_argument('--goal',help='additional natural-language search goal')
    parser.add_argument('--focus',help='extra instruction added to every task, e.g. the racial or mechanic to study')
    parser.add_argument('--prompts',type=Path,help='JSON array of optional per-search prompt variations')
    parser.add_argument('--challenge',action='store_true',help='add competitive prompt variations chosen from recorded outcomes')
    parser.add_argument('--combination-lead',action='store_true',help='the last agent merges the other agents\' compatible gains before finishing')
    parser.add_argument('--leader',action=argparse.BooleanOptionalAction,default=None,
        help='a raid leader agent writes the prompts and messages agents during the round (default with --external-agents)')
    parser.add_argument('--tree-slack',type=int,default=3,help='points an identity talent tree may lose, or another tree gain, from the lineage\'s first build')
    parser.add_argument('--external-agents',action='store_true',help='wait for real subagents to use the prepared workspaces')
    parser.add_argument('--seed',type=int);parser.add_argument('--threads',type=int,default=20);parser.add_argument('--cpus')
    parser.add_argument('--binary',type=Path);parser.add_argument('--run',type=Path);parser.add_argument('--port',type=int,default=8767)
    parser.add_argument('--delegation-owner',type=Path,help=argparse.SUPPRESS)
    args=parser.parse_args()
    if args.list:
        for key in profile_store.keys():
            profile=profile_store.load(key)
            print(f'{key:32} {profile["class"].removeprefix("Class"):8} {profile["label"]}')
        return
    try:
        delegated=delegated_owner(args)
        if delegated:asyncio.run(wait_for_delegated(args,*delegated))
        elif not stop_marker(args,suite_stop_policy(args)):asyncio.run(campaign(args))
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print(f'Simulator search: {exc}',file=sys.stderr);sys.exit(1)

if __name__=='__main__':main()
