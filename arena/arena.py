"""Shared, single-writer simulator evaluator for independent build searches."""
import argparse
import copy
import hashlib
import hmac
import http.server
import json
import math
import os
from pathlib import Path
import queue
import re
import secrets
import shutil
import signal
import statistics
import subprocess
import tempfile
import threading
import time
from datetime import datetime,timezone
from urllib.request import Request,urlopen
from urllib.error import HTTPError

ROOT=Path(__file__).resolve().parents[1]
from run_record import RunRecord,atomic_json,file_hash,utc_now
from candidate_diff import compare,summarize
import bank as banks
import candidate as candidates
import raid
from build_identity import anchored,validate_talents,validate_actions,validate_forbidden,validate_playable,validate_weapons

FIGHTS=1000
# Per-fight data kept in memory and in the evaluation folders, not in leaderboard rows.
HEAVY=('dps_values','bank_scenarios')
# States in which an agent's search has ended. Eliminated agents finished the raid outside the finalists.
TERMINAL=('Finished','Failed','Eliminated')
# How many agents go on to sudden death once every agent has finished the raid.
CORRUPTION_RANK_IDS=frozenset((172,6222,6223,7648,11671,11672,25311))
FROSTFIRE_RANK_IDS=frozenset((401502,1237312,1237313))
IMMOLATE_RANK_IDS=frozenset((348,707,1094,2941,11665,11667,11668,25309))


def promotion_note(candidate):
    """Flag unverified rank stacking and known unsafe action or condition uses.

    The rank check also flags non-overlapping alternation. The pre-pull check
    covers constant-timed Bane of Doom, Corruption and Immolate, not every hostile spell.
    The target-health check is conservative: in a fixed-duration fight such a condition
    can resolve to a constant.
    """
    rotation=candidate.get('rotation',{})
    prepull=rotation.get('prepullActions',rotation.get('prepull_actions',[]))
    for step in prepull if isinstance(prepull,list) else []:
        if not isinstance(step,dict) or step.get('hide'):continue
        action=step.get('action',{});cast=action.get('castSpell',action.get('cast_spell',{})) if isinstance(action,dict) else {}
        spell=cast.get('spellId',cast.get('spell_id',{})) if isinstance(cast,dict) else {}
        spell=spell.get('spellId',spell.get('spell_id')) if isinstance(spell,dict) else spell
        value=step.get('doAtValue',step.get('do_at_value',{}))
        constant=value.get('const',{}) if isinstance(value,dict) else {}
        value=constant.get('val','') if isinstance(constant,dict) else ''
        match=re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*(ms|s|m)\s*',str(value))
        if not match or not str(spell).isdigit():continue
        seconds=float(match.group(1))*{'ms':.001,'s':1,'m':60}[match.group(2)]
        if (int(spell)==603 and seconds<0) or (int(spell) in CORRUPTION_RANK_IDS | IMMOLATE_RANK_IDS and seconds < -2):
            return 'A hostile pre-pull DoT may land before the encounter starts; this candidate requires encounter-legality review.'
    ranks=set();frostfire_ranks=set();unresolved_wing_clip=set();target_health=[]
    def visit(value):
        if isinstance(value,dict):
            for key,child in value.items():
                if key in ('castSpell','cast_spell','multidot','spellCanCast','spell_can_cast') and isinstance(child,dict):
                    action=child.get('spellId',child.get('spell_id',{}))
                    spell=action.get('spellId',action.get('spell_id')) if isinstance(action,dict) else action
                    if str(spell).isdigit():
                        spell=int(spell)
                        if key in ('castSpell','cast_spell','multidot') and spell in CORRUPTION_RANK_IDS:ranks.add(spell)
                        if key in ('castSpell','cast_spell','multidot') and spell in FROSTFIRE_RANK_IDS:frostfire_ranks.add(spell)
                        if key in ('spellCanCast','spell_can_cast') and spell in (2974,14267):unresolved_wing_clip.add(spell)
                if key in ('currentHealth','current_health','currentHealthPercent','current_health_percent') and isinstance(child,dict):
                    source=child.get('sourceUnit',child.get('source_unit',{}))
                    if isinstance(source,dict) and source.get('type') in ('CurrentTarget','Target',2,5):target_health.append(key)
                visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(rotation)
    if target_health:
        return 'A target-health condition can be silently dropped in the fixed-duration encounter and requires review.'
    if len(ranks)>1:
        return 'Multiple Corruption ranks are quarantined: the simulator permits overlapping ranks, but Forever behavior is unverified; non-overlapping alternation may be safe.'
    if len(frostfire_ranks)>1:
        return 'Multiple Frostfire Bolt ranks are quarantined: the simulator permits overlapping ranks, but Forever behavior is unverified; non-overlapping alternation may be safe.'
    return ''


def prepull_damage_note(logs):
    """Report the first observed nonzero hit before time zero, if any."""
    for line in logs.splitlines():
        stamp=re.match(r'^\[(-\d+(?:\.\d+)?)\]',line)
        hit=re.search(r'\[Target \d+\].*? for ([\d.]+) damage\b',line)
        if stamp and hit and float(stamp.group(1))<0 and float(hit.group(1))>0:
            return 'Hostile damage before the pull: '+line
    return ''


# Rage gained earlier than this before the pull would decay out of combat, which the simulator does not model.
# Raid logs show no decay while Bloodrage runs, so its whole effect inside this window is real.
PREPULL_RAGE_SECONDS=10


def prepull_rage_note(logs):
    """Report the first rage gained more than PREPULL_RAGE_SECONDS before the pull, if any."""
    for line in logs.splitlines():
        stamp=re.match(r'^\[(-\d+(?:\.\d+)?)\]',line)
        if stamp and float(stamp.group(1))<-PREPULL_RAGE_SECONDS and re.search(r'\] Gained [\d.]+ rage from',line):
            return (f'Rage gained more than {PREPULL_RAGE_SECONDS} s before the pull is kept, since out-of-combat rage decay is '
                'not simulated: '+line)
    return ''


def reject_constant(value):
    raise ValueError('Nonfinite JSON constant: '+value)


def unique_object(pairs):
    out={}
    for key,value in pairs:
        if key in out:raise ValueError('Duplicate JSON key: '+key)
        out[key]=value
    return out


def decode(text):
    return json.loads(text,parse_constant=reject_constant,object_pairs_hook=unique_object)


def prepare(root,binary,settings=None):
    """Pin the engine, the gear policy and the rules a run's candidates are checked against."""
    settings=settings or {};root=root.resolve();engine=root/'engine/arena-sim';engine.parent.mkdir(exist_ok=True)
    shutil.copy2(binary,engine);engine.chmod(0o700)
    base=decode((root/'base-request.json').read_text())
    original=decode((root/'baseline-candidate.json').read_text())
    agents=settings.get('agents',['agent-01']);fights=settings.get('fights',FIGHTS)
    player=base['raid']['parties'][0]['players'][0]
    trees=decode((root/'talents.json').read_text())
    identity=settings.get('identity')
    if identity and settings.get('preserve_theme',True):
        identity=anchored(identity,settings.get('theme_anchor') or identity['anchor_talents'],settings.get('tree_slack',identity.get('tree_slack',3)))
    else:identity=None
    locked=list(settings.get('locked_fields') or [])
    if set(locked)-set(candidates.FIELDS)-{'rotation'} or 'rotation' in locked:raise ValueError('Only fields other than the rotation can be fixed')
    free=[field for field in candidates.FIELDS if field not in locked]
    rules={'class':player['class'],'spec':candidates.spec_key(player),
        'duration_seconds':base['encounter']['duration'],'duration_variation':base['encounter'].get('durationVariation',0),
        'fights_per_candidate':fights,'agents':list(agents),
        'tree_names':[tree['name'] for tree in trees],'identity':identity,
        'raid_size':raid.size_of(settings.get('raid_size')),
        'option_fields':list(candidates.OPTION_FIELDS.get(player['class'],())),
        'scope':('Gear, enchants, consumables, race, professions, the raid around the player and its buffs, class options, talents '
            'and the APL are free within the rules; the encounter, raid size, distance and reaction time are fixed.') if not locked else
            (f'Only {", ".join(free)} may change; the rest of the build, the encounter, raid size, distance and reaction time are fixed.')}
    if locked:rules['locked_fields']=locked
    if settings.get('bank'):rules['bank']=settings['bank']
    atomic_json(root/'rules.json',rules)
    atomic_json(root/'manifest.json',{'format':'forever-arena-v1','created_at':utc_now(),
        'model':settings.get('model','openai-codex/gpt-6.1-terra'),'reasoning':settings.get('reasoning','high'),
        'engine_sha256':file_hash(engine),'base_request_sha256':file_hash(root/'base-request.json'),
        'baseline_candidate_sha256':file_hash(root/'baseline-candidate.json'),'rules_sha256':file_hash(root/'rules.json'),
        'policy_sha256':file_hash(root/'gear-policy.json'),
        'talent_file':'talents.json','talents_sha256':file_hash(root/'talents.json'),
        'upstream_commit':settings.get('upstream_commit',''),
        'search_seed':settings.get('search_seed',4271000001),'final_seed':settings.get('final_seed',4281000001),
        'fights':fights,'confirm_fights':settings.get('confirm_fights') or fights,
        'min_gain_pct':settings.get('min_gain_pct'),
        'threads':settings.get('threads',20),'agents':agents,
        'theme':identity,'build':settings.get('build','custom'),'goal':settings.get('goal','')})
    canonical(root,original)
    problems=legality(root,original)
    if problems:raise ValueError('The starting build is not legal: '+'; '.join(problems))
    print(json.dumps({'prepared':True,'engine_sha256':file_hash(engine)}),flush=True)


def legality(root,candidate):
    """Ask the pinned engine whether the candidate's character is legal under the run's gear policy."""
    request=candidates.apply(decode((root/'base-request.json').read_text()),candidate)
    with tempfile.NamedTemporaryFile('w',suffix='.json',dir=root) as handle:
        json.dump(request,handle);handle.flush()
        process=subprocess.run([str(root/'engine/arena-sim'),'check','--request',handle.name,'--policy',str(root/'gear-policy.json')],
            capture_output=True,text=True,timeout=60)
    try:return decode(process.stdout)['problems']
    except ValueError:return [process.stderr.strip() or 'The legality check failed']


def talents(root,text):
    if not isinstance(text,str):raise ValueError('talents must be a string')
    trees=decode((root/'talents.json').read_text());parts=text.split('-')
    if len(parts)>len(trees):raise ValueError('Too many talent trees')
    nodes=[];target=[]
    for ti,tree in enumerate(trees):
        raw=parts[ti] if ti<len(parts) else ''
        if len(raw)>len(tree['talents']) or any(c not in '0123456789' for c in raw):raise ValueError('Invalid talent string')
        ranks=[int(c) for c in raw]+[0]*(len(tree['talents'])-len(raw))
        offset=len(nodes);locations={(n['location']['rowIdx'],n['location']['colIdx']):offset+i for i,n in enumerate(tree['talents'])}
        for node,rank in zip(tree['talents'],ranks):
            maximum=node.get('maxPoints',1) or 1
            if rank>maximum:raise ValueError('Talent rank exceeds maximum: '+node['fieldName'])
            prereq=node.get('prereqLocation');pre=None if prereq is None else locations[(prereq['rowIdx'],prereq['colIdx'])]
            nodes.append((ti,node['location']['rowIdx'],maximum,pre));target.append(rank)
    if sum(target)>51:raise ValueError('Talent allocation exceeds 51 points')
    current=[0]*len(nodes)
    while current!=target:
        possible=[i for i,(tree,row,maximum,pre) in enumerate(nodes) if current[i]<target[i]
            and sum(p for p,n in zip(current,nodes) if n[0]==tree)>=5*row
            and (pre is None or current[pre]==nodes[pre][2])]
        if not possible:raise ValueError('Unreachable talent allocation: tier or prerequisite violation')
        current[min(possible,key=lambda i:nodes[i][1])]+=1
    result=[];offset=0
    for tree in trees:
        count=len(tree['talents']);result.append(''.join(str(x) for x in target[offset:offset+count]).rstrip('0'));offset+=count
    return '-'.join(result).rstrip('-')


def rotation_size(value,depth=0):
    if depth>64:raise ValueError('APL nesting exceeds 64 levels')
    if isinstance(value,dict):return 1+sum(rotation_size(v,depth+1) for v in value.values())
    if isinstance(value,list):return 1+sum(rotation_size(v,depth+1) for v in value)
    return 1


_KINDS={}


def item_kinds(root):
    """Item kinds (TwoHand Sword, OneHand Axe, Shield, ...) from the run's catalog, by item ID."""
    key=str(root)
    if key not in _KINDS:
        catalog=decode((root/'catalog.json').read_text())
        kinds={item['id']:item.get('kind','') for options in catalog['slots'].values() for item in options}
        kinds.update({int(item_id):item.get('kind','') for item_id,item in (catalog.get('equipped') or {}).items()})
        _KINDS[key]=kinds
    return _KINDS[key]


def canonical(root,candidate):
    """Normalize a candidate against the starting build and check every rule the engine does not."""
    original=decode((root/'baseline-candidate.json').read_text());rules=decode((root/'rules.json').read_text())
    result=candidates.merge(original,candidate)
    rotation=result['rotation']
    if not isinstance(rotation,dict) or rotation.get('type')!='TypeAPL':raise ValueError('A native TypeAPL rotation is required')
    if rotation_size(rotation)>20000:raise ValueError('APL is too large')
    validate_forbidden(rules.get('identity'),rotation)
    validate_playable(rules.get('identity'),rotation)
    result['talents']=talents(root,result['talents'])
    validate_talents(rules.get('identity'),result['talents'],rules.get('tree_names'))
    if (rules.get('identity') or {}).get('weapon_style'):validate_weapons(rules['identity'],result['equipment'],item_kinds(root))
    locked=rules.get('locked_fields') or []
    if locked:
        start=candidates.merge(original,{})
        changed=[field for field in locked if result[field]!=start[field]]
        if changed:raise ValueError(f"Only the {', '.join(f for f in candidates.FIELDS if f not in locked)} may change in this search; "
            f"{', '.join(changed)} must stay as in the starting build")
    unknown=set(result['options'])-set(rules['option_fields'])
    if unknown:raise ValueError(f"These class options are part of the scenario, not choices: {', '.join(sorted(unknown))}. "
        f"Settable: {', '.join(rules['option_fields']) or 'none'}")
    problems=raid.validate(result['buffs'],rules.get('raid_size') or rules.get('roster'),result['party'],rules['class'],rules.get('spec'))
    if problems:raise ValueError('The raid cannot provide these buffs: '+'; '.join(problems))
    return result,hashlib.sha256(candidates.identity_text(result).encode()).hexdigest()


def names(root):
    """Item, enchant and consumable names from the run's catalog, for describing changes."""
    try:catalog=decode((root/'catalog.json').read_text())
    except (OSError,ValueError):return {'items':{},'enchants':{},'consumables':{}}
    return {'items':{item['id']:item['name'] for options in catalog['slots'].values() for item in options},
        'enchants':{enchant['effect_id']:enchant['name'] for options in catalog['enchants'].values() for enchant in options},
        'consumables':{entry['id']:entry['name'] for options in catalog['consumables'].values() for entry in options}}


def warnings(value):
    found=[]
    if isinstance(value,dict):
        for key,child in value.items():
            if key.lower()=='warnings' and isinstance(child,list):found.extend(str(x) for x in child)
            else:found.extend(warnings(child))
    elif isinstance(value,list):
        for child in value:found.extend(warnings(child))
    return sorted(set(found))


class Arena:
    """One worker owns evaluation, the phases of the round and run-record writes.

    A round has two phases. In the raid every agent searches until it finishes; nobody is cut off. When all
    have finished, the agents with the highest best search scores (manifest finalist_count) go on to sudden
    death and the rest are eliminated. Each finalist can read the others' raid conversations, as they stood
    when sudden death began, and searches on until all finish again. Then every agent's raid-phase best is
    checked on independent fights (for the prompt study), and so are the finalists' final bests, from which
    the winner is chosen.
    """
    def __init__(self,root):
        self.root=root;self.record=RunRecord(root);self.manifest=decode((root/'manifest.json').read_text())
        self.base=decode((root/'base-request.json').read_text());self.rules=decode((root/'rules.json').read_text())
        self.agents=self.manifest['agents'];self.fights=self.manifest['fights']
        self.confirm_fights=self.manifest.get('confirm_fights',self.fights)
        self.search_seed=self.manifest['search_seed'];self.final_seed=self.manifest['final_seed']
        self.agent_states={agent:'Starting' for agent in self.agents}
        self.finalist_count=max(2,int(self.manifest.get('finalist_count',2)))
        self.bank=self.rules.get('bank');self.parse_cache={}
        self.engine=root/'engine/arena-sim';self.jobs=queue.Queue();self.cache={};self.submissions={a:{} for a in self.agents}
        self.baseline=None;self.best={};self.confirmed={};self.reports=[];self.native_fights=0;self.started=time.monotonic()
        self.theories={};self.theory_history=[]
        self.last_scored={};self.eliminations=[];self.nudges=[];self.leader_reports=[]
        # phase: raid, sudden_death, confirming, done. raid_best is each agent's best when the raid ended.
        self.phase='raid';self.finalists=[];self.raid_best={};self.history=[];self.raid_checks={}
        self.token=secrets.token_urlsafe(32);self.control_token=secrets.token_urlsafe(32)
        self.finished=threading.Event()
        # Unix time after which the current phase refuses new scores (search.py sets it per phase), or None.
        self.deadline=None
        self.names=names(root)
        self.baseline_candidate,self.baseline_id=canonical(root,decode((root/'baseline-candidate.json').read_text()))
        note=promotion_note(self.baseline_candidate)
        if note:raise ValueError('Starting build requires review: '+note)
        self.baseline_warnings=None

    def native(self,candidate,identity,seed,count,label):
        if file_hash(self.engine)!=self.manifest['engine_sha256']:raise ValueError('Pinned simulator binary changed')
        if file_hash(self.root/'base-request.json')!=self.manifest['base_request_sha256']:raise ValueError('Locked scenario changed')
        if file_hash(self.root/'rules.json')!=self.manifest['rules_sha256']:raise ValueError('Search rules changed')
        if file_hash(self.root/'gear-policy.json')!=self.manifest['policy_sha256']:raise ValueError('Gear policy changed')
        if file_hash(self.root/self.manifest['talent_file'])!=self.manifest['talents_sha256']:raise ValueError('Talent rules changed')
        if file_hash(self.root/'baseline-candidate.json')!=self.manifest['baseline_candidate_sha256']:raise ValueError('Baseline candidate changed')
        for name,expected in self.manifest.get('source_sha256',{}).items():
            if file_hash(self.root/'source'/name)!=expected:raise ValueError('Pinned evaluator source changed: '+name)
        folder=self.root/'evaluations'/identity;folder.mkdir(parents=True,exist_ok=True)
        request=candidates.apply(self.base,candidate)
        if self.bank and label not in ('smoke','baseline-smoke'):return self.bank_native(candidate,identity,seed,count,label,folder,request)
        if self.bank:
            # The pre-pull check runs where hostile damage reaches most targets: the bank's most targets, its longest fight.
            encounter=request['encounter'];most=max([int(k) for k in self.bank['targets']]+[1+len(r['adds']) for r in self.bank.get('replays') or []])
            encounter['targets']=[copy.deepcopy(encounter['targets'][0]) for _ in range(most)]
            encounter['duration'],encounter['durationVariation']=self.bank['duration_max'],0
        request['simOptions']={'iterations':count,'randomSeed':str(seed),'saveAllValues':True,'useLabeledRands':True}
        rotation=candidate['rotation']
        trace_prepull=label in ('smoke','baseline-smoke') and bool(rotation.get('prepullActions',rotation.get('prepull_actions',[])))
        if trace_prepull:request['simOptions']['debugFirstIteration']=True
        input_path=folder/(label+'-request.json');output_path=folder/(label+'-result.json')
        atomic_json(input_path,request);atomic_json(folder/'candidate.json',candidate)
        started=time.monotonic()
        process=subprocess.run([str(self.engine),'sim','--request',str(input_path),'--output',str(output_path),
            '--threads',str(self.manifest['threads']),'--policy',str(self.root/'gear-policy.json')],capture_output=True,text=True,timeout=300)
        (folder/(label+'-stderr.txt')).write_text(process.stderr)
        if process.returncode:
            try:legal=decode(output_path.read_text()).get('legality')
            except (OSError,ValueError):legal=None
            if legal:raise ValueError('Not a legal character: '+'; '.join(legal))
            raise ValueError('Native simulation failed: '+process.stderr[-3000:])
        result=decode(output_path.read_text())
        if result.get('error'):raise ValueError('Native simulation error: '+str(result['error']))
        trace_note=(prepull_damage_note(result.get('logs','')) or prepull_rage_note(result.get('logs',''))) if trace_prepull else ''
        if trace_prepull:
            result.pop('logs',None)
            if trace_note:(folder/(label+'-prepull-violation.txt')).write_text(trace_note+'\n')
            atomic_json(output_path,result)
        scores=result.get('raidMetrics',{}).get('dps',{}).get('allValues',[])
        if len(scores)!=count or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in scores):raise ValueError('Incomplete/nonfinite per-fight scores')
        if not any(scores):
            raise ValueError('The character dealt no damage in any fight. Melee characters start out of range: a pre-pull '
                'action that closes the distance must run before 0 s (Charge cannot be used in combat).')
        average=statistics.mean(scores)
        # JSON output omits a zero mean.
        if abs(average-result['raidMetrics']['dps'].get('avg',0.0))>1e-6:raise ValueError('Native mean disagrees with individual fight scores')
        notices=warnings(result)
        if self.baseline_warnings is not None and set(notices)-set(self.baseline_warnings):raise ValueError('New simulator/APL warnings: '+str(sorted(set(notices)-set(self.baseline_warnings))))
        validate_actions(self.rules.get('identity'),result)
        self.native_fights+=count
        return {'mean_dps':average,'standard_error':statistics.stdev(scores)/math.sqrt(count) if count>1 else 0,
            'fights':count,'seed_start':seed,'dps_values':scores,'warnings':notices,'prepull_damage_note':trace_note,
            'seconds':time.monotonic()-started,'result_file':str(output_path),'candidate_id':identity}

    def bank_native(self,candidate,identity,seed,count,label,folder,request):
        """Score a candidate on the run's bank: each fight's DPS times its target count's scale, less the penalty for
        APL entries that change no fight."""
        spec=banks.scenarios(self.bank,seed,count)
        input_path=folder/(label+'-request.json');bank_path=folder/(label+'-bank.json');output_path=folder/(label+'-result.json')
        atomic_json(input_path,request);atomic_json(bank_path,spec);atomic_json(folder/'candidate.json',candidate)
        started=time.monotonic()
        process=subprocess.run([str(self.engine),'bank','--request',str(input_path),'--bank',str(bank_path),'--output',str(output_path),
            '--results',str(folder/(label+'-scenarios')),'--threads',str(self.manifest['threads']),
            '--policy',str(self.root/'gear-policy.json')],capture_output=True,text=True,timeout=1800)
        (folder/(label+'-stderr.txt')).write_text(process.stderr)
        if process.returncode:
            try:legal=decode(output_path.read_text()).get('legality')
            except (OSError,ValueError):legal=None
            if legal:raise ValueError('Not a legal character: '+'; '.join(legal))
            raise ValueError('Native simulation failed: '+process.stderr[-3000:])
        result=decode(output_path.read_text())
        values=result.get('raidMetrics',{}).get('dps',{}).get('allValues',[])
        if len(values)!=count or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in values):raise ValueError('Incomplete/nonfinite per-fight scores')
        notices=warnings(result)
        if self.baseline_warnings is not None and set(notices)-set(self.baseline_warnings):raise ValueError('New simulator/APL warnings: '+str(sorted(set(notices)-set(self.baseline_warnings))))
        validate_actions(self.rules.get('identity'),result)
        unused=result.get('unused',[]);penalty=self.bank.get('unused_entry_penalty_pct',0)*len(unused)
        factor=max(0.0,1-penalty/100);scores=[value*factor for value in values]
        self.native_fights+=count
        average=statistics.mean(scores)
        return {'mean_dps':average,'standard_error':statistics.stdev(scores)/math.sqrt(count) if count>1 else 0,
            'fights':count,'seed_start':seed,'dps_values':scores,'warnings':notices,'prepull_damage_note':'',
            'seconds':time.monotonic()-started,'result_file':str(output_path),'candidate_id':identity,
            'score_before_penalty':statistics.mean(values),'unused_entry_penalty_pct':penalty,
            'unused_entries':[{'path':entry['path'],**({'hidden':True} if entry.get('hidden') else {}),
                'action':json.dumps(entry.get('action'),separators=(',',':'))[:200]} for entry in unused],
            'scenario_results':str(folder/(label+'-scenarios')),
            'bank_scenarios':[{key:row[key] for key in ('targets','fights','mean_dps','dps_values','durations','starting_rage','opponent','bare','name') if key in row}
                for row in result['scenarios']]}

    def initialize(self):
        self.record.status('Running','Calibrating the starting build')
        build=self.manifest['build'];fights=self.fights;duration=self.rules['duration_seconds']
        atomic_json(self.root/'display.json',{'title':f'{build} · round {self.manifest.get("chain_round") or 1}',
            'subtitle':f"{len(self.agents)} agents · {fights} fights per score · "+(
                f"{len({r['name'] for r in self.bank['replays']})} raid bosses" if (self.bank or {}).get('replays') else
                f"{self.bank['duration_min']:g}–{self.bank['duration_max']:g} s, {', '.join(self.bank['targets'])} targets" if self.bank else f"{duration:g} s encounter")})
        self.record.event('arena_started',model=self.manifest['model'],agents=self.agents,fights=self.fights)
        smoke=self.native(self.baseline_candidate,self.baseline_id,self.search_seed,min(8,self.fights),'baseline-smoke')
        if smoke.get('prepull_damage_note'):raise ValueError('Starting build requires review: '+smoke['prepull_damage_note'])
        self.baseline_warnings=smoke['warnings']
        self.baseline=self.native(self.baseline_candidate,self.baseline_id,self.search_seed,self.fights,'search')
        self.cache[self.baseline_id]=self.baseline
        atomic_json(self.root/'baseline-search.json',self.baseline)
        self.record.event('baseline_complete',mean_dps=self.baseline['mean_dps'],standard_error=self.baseline['standard_error'],fights=self.fights,seconds=self.baseline['seconds'])
        self.best={agent:{**{k:v for k,v in self.baseline.items() if k not in HEAVY},'agent':agent,
            'candidate_file':str(self.root/'evaluations'/self.baseline_id/'candidate.json'),
            'paired_gain':0,'paired_standard_error':0,'evaluations_used':0} for agent in self.agents}
        self.publish()
        self.record.status('Running','Waiting for search proposals')

    def publish(self):
        # The leaderboard is rewritten after every score, so it stays compact: each candidate's changes are in
        # evaluations/<id>/changes.json, and with them a 30-agent raid's board took longer to write than to simulate.
        light=lambda row:{key:value for key,value in row.items() if key!='changes'}
        atomic_json(self.root/'leaderboard.json',{'baseline_dps':self.baseline['mean_dps'],
            'best':{agent:light(row) for agent,row in self.best.items()},
            'submissions':{agent:{identity:light(row) for identity,row in rows.items()} for agent,rows in self.submissions.items()},
            'agent_states':self.agent_states,'native_fights':self.native_fights,
            'last_scored':self.last_scored,'phase':self.phase,'finalists':self.finalists,'finalist_count':self.finalist_count,
            'raid_best':{agent:light(row) for agent,row in self.raid_best.items()},
            'history':self.history,'updated_at':utc_now()},indent=None)
        atomic_json(self.root/'arena.json',{'phase':self.phase,'deadline':self.deadline,'finalists':self.finalists,'eliminations':self.eliminations,
            'nudges':self.nudges,'leader_reports':self.leader_reports})

    def set_deadline(self,job):
        """Refuse new scores after job['at'] (Unix time), or lift the limit with None."""
        at=job.get('at')
        if at is not None and (not isinstance(at,(int,float)) or not math.isfinite(at)):raise ValueError('Invalid deadline')
        self.deadline=at;self.record.event('deadline',phase=self.phase,at=at);self.publish()
        return {'phase':self.phase,'deadline':at}

    def progress(self,job):
        agent=job['agent'];state=job['state']
        if agent not in self.agents or state not in ('Working','Finished','Failed'):
            raise ValueError('Invalid search progress')
        if self.agent_states[agent]=='Eliminated':return {'agent':agent,'state':'Eliminated'}
        self.agent_states[agent]=state;self.record.event('search_status',agent=agent,state=state)
        self.publish()
        if all(value in TERMINAL for value in self.agent_states.values()):self.finished.set()
        return {'agent':agent,'state':state}

    def standings(self):
        """Agents that finished with a scored build, best search score first; ties go to fewer scores."""
        scored=[agent for agent in self.agents if self.agent_states[agent]!='Failed' and self.submissions[agent]]
        return sorted(scored,key=lambda agent:(-self.best[agent]['mean_dps'],len(self.submissions[agent]),agent))

    def sudden_death(self,job):
        """End the raid: the top finalist_count go on to sudden death, everyone else who finished is eliminated.

        Called once every agent has finished. With fewer than two scored agents there is no sudden death.
        """
        if self.phase!='raid':raise ValueError('The raid has already ended')
        if not all(state in TERMINAL for state in self.agent_states.values()):raise ValueError('Agents are still searching')
        self.raid_best={agent:{k:v for k,v in self.best[agent].items()} for agent in self.agents}
        ranked=self.standings()
        self.finalists=ranked[:self.finalist_count] if len(ranked)>=2 else []
        for place,agent in enumerate(ranked,1):
            if agent in self.finalists:continue
            best=self.best[agent];self.agent_states[agent]='Eliminated'
            self.eliminations.append({'agent':agent,'place':place,'best_dps':best['mean_dps'],'gain':best.get('paired_gain',0),
                'scored':len(self.submissions[agent]),'at':utc_now()})
        if not self.finalists:
            self.phase='confirming';self.publish()
            return {'finalists':[],'eliminated':[row['agent'] for row in self.eliminations]}
        rivals={agent:[other for other in self.finalists if other!=agent] for agent in self.finalists}
        for agent in self.finalists:self.agent_states[agent]='Working'
        self.phase='sudden_death';self.finished.clear();self.phase_started=time.monotonic()
        record={'finalists':self.finalists,'rivals':rivals,'eliminated':[row['agent'] for row in self.eliminations],
            'standings':[{'agent':agent,'place':place,'best_dps':self.best[agent]['mean_dps'],'gain':self.best[agent].get('paired_gain',0)}
                for place,agent in enumerate(ranked,1)],'started_at':utc_now()}
        atomic_json(self.root/'sudden-death.json',record)
        self.record.event('sudden_death',finalists=self.finalists,eliminated=record['eliminated'])
        self.publish()
        return record

    def agent_id(self,agent):
        """The subagent ID the caller recorded for a workspace, or None."""
        try:
            for entry in decode((self.root/'subagents.json').read_text()):
                if entry.get('workspace')==agent and entry.get('status')=='fulfilled':
                    value=entry.get('value');value=json.loads(value) if isinstance(value,str) and value.startswith('{') else value
                    return value.get('id') or value.get('agentId') if isinstance(value,dict) else value
        except (OSError,ValueError):pass
        return None

    def steer(self,job):
        """Record a leader message to one agent, or to every working agent with agent 'raid'.

        Returns the subagent IDs to send it to. `style` labels the kind of pressure for the prompt study.
        """
        agent=job.get('agent');message=job.get('message');style=job.get('style') or None
        targets=[a for a in self.agents if self.agent_states[a] in ('Starting','Working')] if agent=='raid' else [agent]
        if agent!='raid' and agent not in self.agents:raise ValueError('Unknown search workspace; use agent-NN or raid')
        if not isinstance(message,str) or not message.strip() or len(message)>1200:
            raise ValueError('A message must contain 1–1200 characters')
        if style is not None and not (isinstance(style,str) and re.fullmatch(r'[a-z][a-z0-9_]{1,40}',style)):
            raise ValueError('style must be a short lower-case slug, such as rival_found')
        message=' '.join(message.split())
        row=self.record.event('leader_nudge',agent=agent,message=message,style=style)
        manifest=decode((self.root/'manifest.json').read_text())
        sent=[]
        for target in targets:
            self.nudges.append({'agent':target,'to':agent,'message':message,'style':style,'at':row['recorded_at'],
                'phase':self.phase,'state':self.agent_states[target],'best_gain':self.best[target].get('paired_gain',0)})
            manifest.setdefault('prompt_steering',{}).setdefault(target,[]).append(message)
            manifest.setdefault('prompt_steering_styles',{}).setdefault(target,[]).append(style)
            sent.append({'agent':target,'agent_id':self.agent_id(target),'state':self.agent_states[target]})
        atomic_json(self.root/'manifest.json',manifest)
        self.publish()
        return {'recorded':True,'send_to':sent}

    def leader_report(self,job):
        message=job.get('message')
        if not isinstance(message,str) or not message.strip() or len(message)>6000:
            raise ValueError('A report must contain 1–6000 characters')
        row=self.record.event('leader_report',message=message.strip())
        self.leader_reports.append({'message':message.strip(),'at':row['recorded_at']})
        self.publish()
        return {'recorded':True}

    def report(self,job):
        agent=job['agent'];message=job.get('message')
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        if not isinstance(message,str) or not message.strip() or len(message)>4000:
            raise ValueError('Report must contain 1–4000 characters')
        message=message.strip()
        row=self.record.event('agent_report',agent=agent,message=message)
        self.reports.append({'search':agent,'report':message,'recorded_at':row['recorded_at']})
        self.publish()
        return {'reported':True,'recorded_at':row['recorded_at']}

    def theory(self,job):
        """Record an agent's current explanation of what limits the build and how it is testing it."""
        agent=job['agent'];text=job.get('theory')
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        if not isinstance(text,str) or not text.strip() or len(text)>2000:
            raise ValueError('A theory must contain 1–2000 characters')
        text=' '.join(text.split())
        row=self.record.event('agent_theory',agent=agent,theory=text)
        previous=self.theories.get(agent,{})
        entry={'text':text,'recorded_at':row['recorded_at'],'revisions':previous.get('revisions',0)+1,
            'scored':len(self.submissions[agent]),'best_gain':self.best.get(agent,{}).get('paired_gain')}
        self.theories[agent]=entry;self.theory_history.append({'agent':agent,**entry})
        atomic_json(self.root/'theories.json',{'agents':self.theories,'history':self.theory_history})
        self.publish()
        return {'recorded':True,'revision':entry['revisions'],'recorded_at':entry['recorded_at']}

    def finish(self,job):
        agent=job['agent']
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        count=len(self.submissions[agent]);best=self.best[agent]
        if self.agent_states[agent]=='Eliminated':
            return {'state':'Eliminated','finished':True,'evaluations':count,'best':best,
                'reason':f'You finished outside the top {self.finalist_count} and were eliminated; your search has ended.'}
        if self.agent_states[agent] in TERMINAL:
            return {'state':self.agent_states[agent],'finished':True,'evaluations':count,'best':best}
        # The goal is the highest score an agent can reach, so finishing takes a note on what was tried and why
        # nothing more helps; a search that found nothing above the baseline finishes as a plateau.
        reason=job.get('reason','')
        # A finish sent as the raid's time ran out can arrive just after sudden death (or the winner's stage) began,
        # before the agent has its message; it must not end the new phase. Within a few minutes of a phase's start,
        # finishing needs a build scored in that phase.
        if (self.phase in ('sudden_death','winner_stage') and time.monotonic()-getattr(self,'phase_started',0)<300
                and not any(row.get('phase')==self.phase for row in self.submissions[agent].values())):
            return {'state':'Working','finished':False,'evaluations':count,'best':best,
                'reason':f'{self.phase.replace("_"," ").capitalize()} has just begun and you go on in it: wait for its message, '
                    'then keep searching. This finish is ignored.'}
        if not count:
            return {'state':'Working','finished':False,'evaluations':0,'best':best,
                'reason':'No build has been scored yet. Score builds before finishing.'}
        if not isinstance(reason,str) or not reason.strip():
            return {'state':'Working','finished':False,'evaluations':count,'best':best,
                'reason':'Finish with --note "what you tried and why no further change raises the score". The goal is the highest '
                    'score you can reach; keep searching if a change might still raise it.'}
        plateau=bool(job.get('plateau')) or not (bool(self.manifest.get('goal')) or best['mean_dps']>self.baseline['mean_dps'])
        self.record.event('agent_plateau' if plateau else 'agent_finish',agent=agent,reason=reason.strip()[:4000],phase=self.phase)
        self.progress({'agent':agent,'state':'Finished'})
        return {'state':'Finished','finished':True,**({'plateau':True} if plateau else {}),'evaluations':count,'best':best,
            'phase':self.phase}

    def submit(self,job):
        agent=job['agent']
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        if self.agent_states[agent]=='Eliminated':
            raise ValueError(f'You finished outside the top {self.finalist_count} and were eliminated. Your search has ended: stop and report what you found.')
        if self.agent_states[agent] in TERMINAL:
            raise ValueError('You have finished. ' + (f'Wait: when every agent has finished, the top {self.finalist_count} go on to sudden death.' if self.phase=='raid' else 'This search has ended.'))
        if self.deadline is not None and time.time()>self.deadline:
            ended=datetime.fromtimestamp(self.deadline).astimezone().strftime('%H:%M')
            raise ValueError(f'Time is up: this {self.phase.replace("_"," ")} ended at {ended} and new scores are refused. Your best scored '
                'build stands and the arena finishes your search itself; report what you found. If you go on to the next phase, '
                'its message will reach you.')
        if self.agent_states[agent]=='Starting':self.progress({'agent':agent,'state':'Working'})
        candidate,identity=canonical(self.root,job['candidate'])
        if identity in self.submissions[agent]:return {**self.submissions[agent][identity],'duplicate':True}
        self.record.status('Running',f'Evaluating {agent}: {identity[:12]}')
        self.record.event('candidate_started',agent=agent,candidate_id=identity,fights=self.fights)
        cached=identity in self.cache
        if not cached:
            smoke=self.native(candidate,identity,self.search_seed,min(8,self.fights),'smoke')
            self.cache[identity]=self.native(candidate,identity,self.search_seed,self.fights,'search')
            self.cache[identity]['prepull_damage_note']=smoke.get('prepull_damage_note','')
        raw=self.cache[identity];differences=[x-y for x,y in zip(raw['dps_values'],self.baseline['dps_values'])]
        changes=compare(self.baseline_candidate,candidate,self.names)
        atomic_json(self.root/'evaluations'/identity/'changes.json',changes)
        gain=statistics.mean(differences);se=statistics.stdev(differences)/math.sqrt(self.fights)
        note=promotion_note(candidate) or raw.get('prepull_damage_note','')
        previous_best=self.best.get(agent,{}).get('mean_dps',self.baseline['mean_dps'])
        parse=self.guard_checks(candidate,identity) if self.bank and banks.guards(self.bank) and not note and raw['mean_dps']>previous_best else None
        # guard_checks returns a single guard's result bare, and several under 'guards'.
        for guard,check in zip(banks.guards(self.bank),(parse or {}).get('guards') or ([parse] if parse else [])):
            margin=0 if guard.get('strict') else 1.96*check['parse_standard_error']
            if check['parse_gain']+margin<-guard['tolerance_dps']:
                note=(("Worse" if guard.get('strict') else "Reliably worse")+f" than the starting build on the {banks.guard_fight(guard)} single-target "
                    +("fight" if len(banks.guards(self.bank))>1 else "parse")+": "
                    f"{check['parse_gain']:+.1f} \u00b1 {check['parse_standard_error']:.1f} {banks.guard_unit(guard)}"
                    +(" less damage taken" if guard.get('lower_is_better') else ""));break
        best=max(raw['mean_dps'],previous_best) if not note else previous_best
        row={k:v for k,v in raw.items() if k not in HEAVY}
        if self.bank:row['breakdown']=banks.breakdown({'scenarios':raw['bank_scenarios']},{'scenarios':self.baseline['bank_scenarios']})
        row.update(agent=agent,paired_gain=gain,paired_standard_error=se,paired_lower95=gain-1.96*se,
            paired_upper95=gain+1.96*se,best_dps=best,cached=cached,
            candidate_file=str(self.root/'evaluations'/identity/'candidate.json'),
            evaluations_used=len(self.submissions[agent])+1,phase=self.phase,
            fights_per_second=self.fights/raw['seconds'],changes=changes,
            promotion_eligible=not bool(note),promotion_note=note,**(parse or {}),
            rationale=str(job.get('rationale',''))[:2000])
        self.submissions[agent][identity]=row
        improved=not note and (agent not in self.best or raw['mean_dps']>self.best[agent]['mean_dps'])
        if improved:self.best[agent]=row
        self.last_scored[agent]=utc_now()
        self.history.append([round(time.monotonic()-self.started,1),agent,round(gain,3),bool(improved),self.phase=='sudden_death'])
        self.record.event('candidate_result',**row)
        self.publish()
        self.record.status('Running','Waiting for search proposals')
        return row

    def guard_checks(self,candidate,identity,seed=None,count=None,label='parse'):
        """The candidate against every guard: the first guard's result as parse_* fields, and all of them under
        guards when there are several."""
        checks=[self.parse_check(candidate,identity,seed,count,label,guard) for guard in range(len(banks.guards(self.bank)))]
        if len(checks)==1:return checks[0]
        return {**checks[0],'guards':[{'metric':g.get('metric','dps'),**c} for g,c in zip(banks.guards(self.bank),checks)]}

    def parse_values(self,candidate,identity,seed,count,label,guard=0):
        """Per-fight values on one of the bank's guards (one target, fixed length), cached by candidate, label and guard."""
        key=(identity,label,guard)
        if key not in self.parse_cache:
            request=candidates.apply(self.base,candidate);(self.root/'evaluations'/identity).mkdir(parents=True,exist_ok=True)
            output=banks.run(self.engine,request,banks.parse_scenarios(banks.guards(self.bank)[guard],seed,count,self.bank),self.manifest['threads'],
                policy=self.root/'gear-policy.json',folder=self.root/'evaluations'/identity)
            self.parse_cache[key]=output['scenarios'][0]['dps_values']
            self.native_fights+=count
        return self.parse_cache[key]

    def parse_check(self,candidate,identity,seed=None,count=None,label='parse',guard=0):
        """The candidate's paired gain over the starting build on the parse: its own value less the starting build's, or
        for a lower-is-better guard such as damage taken, the starting build's less its own."""
        rule=banks.guards(self.bank)[guard]
        seed=self.search_seed+7_000_000 if seed is None else seed;count=count or rule['fights']
        mine=self.parse_values(candidate,identity,seed,count,label,guard)
        start=self.parse_values(self.baseline_candidate,self.baseline_id,seed,count,label,guard)
        diff=[b-a for a,b in zip(mine,start)] if rule.get('lower_is_better') else [a-b for a,b in zip(mine,start)]
        return {'parse_dps':statistics.mean(mine),'parse_gain':statistics.mean(diff),
            'parse_standard_error':statistics.stdev(diff)/math.sqrt(len(diff)) if len(diff)>1 else 0.0}

    def holdout(self,cache,baseline,best,count):
        """Score a recorded best build on the independent bank and pair it with the baseline there."""
        identity=best['candidate_id'];candidate=decode(Path(best['candidate_file']).read_text())
        candidate,observed=canonical(self.root,candidate)
        if observed!=identity:raise ValueError('Finalist candidate no longer matches its evaluated hash')
        if identity not in cache:cache[identity]=self.native(candidate,identity,self.final_seed,count,'holdout')
        raw=cache[identity];diff=[x-y for x,y in zip(raw['dps_values'],baseline['dps_values'])]
        row={k:v for k,v in raw.items() if k not in HEAVY}
        if self.bank:row['breakdown']=banks.breakdown({'scenarios':raw['bank_scenarios']},{'scenarios':baseline['bank_scenarios']})
        row.update(paired_gain=statistics.mean(diff),paired_standard_error=statistics.stdev(diff)/math.sqrt(count))
        if self.bank and banks.guards(self.bank):
            row.update(self.guard_checks(candidate,identity,self.final_seed+7_000_000,count,'parse-holdout'))
        return row

    def confirm(self):
        """Check builds on independent fights: every agent's raid best for the prompt study, and the finalists'
        final bests for the winner, with a familywise bound over the finalists."""
        self.phase='confirming';self.record.status('Evaluating','Independent checks');self.publish()
        count=self.confirm_fights
        baseline=self.native(self.baseline_candidate,self.baseline_id,self.final_seed,count,'holdout')
        cache={self.baseline_id:baseline}
        # Kept for the winner's stage, which scores its build on the same independent fights.
        self.final_cache,self.final_baseline=cache,baseline
        raid_best=self.raid_best or self.best
        for agent in self.agents:
            if not self.submissions[agent] or self.agent_states[agent]=='Failed' and agent not in self.finalists:continue
            row=self.holdout(cache,baseline,raid_best[agent],count);row['agent']=agent
            self.raid_checks[agent]=row
            self.record.event('raid_check',agent=agent,candidate_id=row['candidate_id'],paired_gain=row['paired_gain'],
                paired_standard_error=row['paired_standard_error'])
        finalists=self.finalists or [agent for agent in self.agents if self.agent_states[agent]=='Finished' and self.submissions[agent]]
        alpha=self.manifest.get('confirmation_alpha',.05)
        minimum=self.manifest.get('min_gain_pct')
        coefficient=statistics.NormalDist().inv_cdf(1-alpha/(max(1,len(finalists))*(2 if minimum is not None else 1)))
        confirmed={}
        for agent in finalists:
            row=self.holdout(cache,baseline,self.best[agent],count)
            gain,se=row['paired_gain'],row['paired_standard_error']
            scope='two-sided interval' if minimum is not None else 'one-sided lower bound'
            row.update(agent=agent,familywise_lower_bound=gain-coefficient*se,familywise_upper_bound=gain+coefficient*se,
                confirmed_improvement=gain-coefficient*se>0,confirmation_alpha=alpha,
                scope=f'Approximate familywise {100*(1-alpha):g}% {scope} over {len(finalists)} finalists')
            confirmed[agent]=row;self.confirmed[agent]=row
            self.record.event('confirmation_result',**row)
        threshold=None if minimum is None else baseline['mean_dps']*minimum/100
        plateau=(bool(confirmed) and all(row['familywise_upper_bound']<threshold for row in confirmed.values())) if threshold is not None else None
        result={'complete':True,'baseline':{k:v for k,v in baseline.items() if k!='bank_scenarios'},'confirmed':confirmed,'search_best':self.best,
            'raid_best':raid_best,'raid_checks':self.raid_checks,'finalists':self.finalists,'eliminations':self.eliminations,
            'plateau':plateau,'min_gain_pct':minimum,'practical_threshold_dps':threshold,
            'native_fights':self.native_fights,'goal':self.manifest.get('goal',''),
            'goal_compliance':'Review separately' if self.manifest.get('goal') else 'No additional goal'}
        winners=[row for row in confirmed.values() if row['confirmed_improvement']]
        winner=max(winners,key=lambda row:row['mean_dps']) if winners else None
        identity=winner['candidate_id'] if winner else self.baseline_id
        candidate=decode((self.root/'evaluations'/identity/'candidate.json').read_text())
        atomic_json(self.root/'winner-candidate.json',candidate)
        shutil.copy2(self.root/'evaluations'/identity/'holdout-request.json',self.root/'winner-request.json')
        result['winner']=winner
        atomic_json(self.root/'summary.json',result);self.record.status('Completed','Search and independent checks saved')
        self.phase='done';self.publish()
        return {**result,'baseline':{k:v for k,v in baseline.items() if k not in HEAVY}}

    def winner_stage(self,job):
        """Reopen the search for the round's winner, who may read the other finalists' whole searches and improve on
        its confirmed build. Called after confirm; a round without a winning finalist has no stage."""
        if self.phase!='done':raise ValueError('The winner\'s stage follows the independent checks')
        summary=decode((self.root/'summary.json').read_text())
        agent=(summary.get('winner') or {}).get('agent')
        if agent not in self.agents:return {'winner':None}
        self.stage={'winner':agent,'rivals':[other for other in self.finalists if other!=agent],
            'confirmed':{k:summary['winner'].get(k) for k in ('candidate_id','mean_dps','paired_gain','paired_standard_error')},
            'started_at':utc_now()}
        atomic_json(self.root/'winner-stage.json',self.stage)
        self.agent_states[agent]='Working';self.phase='winner_stage';self.finished.clear();self.phase_started=time.monotonic()
        self.record.status('Running',f'Winner\'s stage: {agent}');self.record.event('winner_stage',agent=agent)
        self.publish()
        return self.stage

    def winner_confirm(self,job):
        """Check the winner's stage on the round's independent fights: its best build replaces the confirmed winner
        only if it beats it there, paired fight by fight, with a one-sided 95% lower bound above zero."""
        if self.phase!='winner_stage':raise ValueError('There is no winner\'s stage to check')
        if not all(state in TERMINAL for state in self.agent_states.values()):raise ValueError('The winner is still searching')
        agent,previous=self.stage['winner'],self.stage['confirmed']['candidate_id']
        self.phase='confirming';self.record.status('Evaluating','Independent check of the winner\'s stage');self.publish()
        summary=decode((self.root/'summary.json').read_text())
        outcome={'agent':agent,'previous_candidate':previous,'candidate_id':self.best[agent]['candidate_id'],
            'scored':sum(row.get('phase')=='winner_stage' for row in self.submissions[agent].values()),'adopted':False}
        if outcome['candidate_id']!=previous:
            count=self.confirm_fights;cache,baseline=self.final_cache,self.final_baseline
            row=self.holdout(cache,baseline,self.best[agent],count);row['agent']=agent
            diff=[x-y for x,y in zip(cache[outcome['candidate_id']]['dps_values'],cache[previous]['dps_values'])]
            gain,se=statistics.mean(diff),statistics.stdev(diff)/math.sqrt(count)
            lower=gain-statistics.NormalDist().inv_cdf(.95)*se
            outcome.update(gain_over_previous=gain,standard_error=se,lower_bound=lower,adopted=lower>0,
                holdout_gain=row['paired_gain'],holdout_standard_error=row['paired_standard_error'])
            if lower>0:
                row.update(confirmed_improvement=True,winner_stage=True,familywise_lower_bound=row['paired_gain']-
                    statistics.NormalDist().inv_cdf(.95)*row['paired_standard_error'],
                    scope='One-sided 95% lower bound; the winner\'s stage build beat the confirmed winner on the same fights')
                summary['winner_before_stage']=summary.get('winner');summary['winner']=row
                candidate=decode(Path(self.best[agent]['candidate_file']).read_text())
                atomic_json(self.root/'winner-candidate.json',candidate)
                shutil.copy2(self.root/'evaluations'/outcome['candidate_id']/'holdout-request.json',self.root/'winner-request.json')
        summary['winner_stage']=outcome
        atomic_json(self.root/'summary.json',summary)
        self.record.event('winner_stage_result',**outcome)
        self.record.status('Completed','Search, independent checks and the winner\'s stage saved')
        self.phase='done';self.publish()
        return outcome

    def worker(self):
        while True:
            task=self.jobs.get()
            if task is None:return
            kind,payload,event,answer=task
            try:
                answer['result']={'submit':self.submit,'report':self.report,'theory':self.theory,'finish':self.finish,
                    'steer':self.steer,'leader_report':self.leader_report,'sudden_death':self.sudden_death,
                    'progress':self.progress,'confirm':lambda _:self.confirm(),'winner_stage':self.winner_stage,
                    'winner_confirm':self.winner_confirm,'deadline':self.set_deadline}[kind](payload)
            except BaseException as exc:
                answer['error']=str(exc);self.record.event('candidate_failed',agent=payload.get('agent','coordinator'),error=str(exc))
                self.record.status('Running','Waiting for a valid proposal')
            finally:event.set()


def serve(root,control_file):
    if (root/'leaderboard.json').exists():raise ValueError('Existing arena ledger requires explicit recovery')
    arena=Arena(root)
    try:arena.initialize()
    except BaseException as exc:
        arena.record.status('Failed','Evaluator initialization failed',error=str(exc))
        arena.record.event('failed',error=str(exc));raise
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            kind=self.path.strip('/')
            token=arena.control_token if kind in ('confirm','progress','wait','sudden_death','winner_stage','winner_confirm','deadline') else arena.token
            if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):
                self.send_error(403);return
            try:
                length=int(self.headers.get('Content-Length','0'))
                if length<1 or length>2*1024**2:raise ValueError('Invalid request size')
                payload=decode(self.rfile.read(length))
                if kind=='wait':
                    value=payload.get('timeout');timeout=None if value is None else float(value)
                    if timeout is not None and (not math.isfinite(timeout) or not 0<=timeout<=threading.TIMEOUT_MAX):
                        raise ValueError('Invalid wait timeout')
                    answer={'result':{'done':arena.finished.wait(timeout),'states':dict(arena.agent_states)}}
                elif kind in ('submit','report','theory','finish','confirm','progress','steer','leader_report','sudden_death',
                        'winner_stage','winner_confirm','deadline'):
                    event=threading.Event();answer={};arena.jobs.put((kind,payload,event,answer));event.wait()
                else:raise ValueError('Unknown operation')
                body=json.dumps(answer,allow_nan=False).encode();self.send_response(200 if 'result' in answer else 400)
                self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            except (ValueError,json.JSONDecodeError) as exc:self.send_error(400,str(exc))
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    url=f'http://127.0.0.1:{server.server_port}'
    atomic_json(root/'endpoint.json',{'url':url,'token':arena.token})
    (root/'endpoint.json').chmod(0o600)
    atomic_json(control_file,{'url':url,'token':arena.control_token});control_file.chmod(0o600)
    worker=threading.Thread(target=arena.worker,daemon=True);worker.start()
    def stop(signum,frame):
        threading.Thread(target=server.shutdown,daemon=True).start()
    signal.signal(signal.SIGTERM,stop);signal.signal(signal.SIGINT,stop)
    arena.record.event('evaluator_ready',baseline_dps=arena.baseline['mean_dps'],fights=arena.fights)
    try:server.serve_forever()
    finally:
        server.server_close();arena.jobs.put(None);worker.join()
        status=decode((root/'status.json').read_text())
        if status['state'] in ('Running','Evaluating','Starting'):
            arena.record.status('Stopped','Evaluator stopped; completed results preserved')


def call(root,operation,payload,control_file=None):
    endpoint=decode((control_file if control_file is not None else root/'endpoint.json').read_text())
    request=Request(endpoint['url']+'/'+operation,data=json.dumps(payload).encode(),
        headers={'Authorization':'Bearer '+endpoint['token'],'Content-Type':'application/json'},method='POST')
    wait=payload.get('timeout') if operation=='wait' else 0
    timeout=None if operation=='wait' and wait is None else max(900,float(wait)+30)
    try:
        with urlopen(request,timeout=timeout) as response:answer=decode(response.read())
    except HTTPError as exc:
        body=exc.read().decode(errors='replace')
        try:answer=decode(body)
        except ValueError:raise ValueError(f'Evaluator HTTP {exc.code}: {body[:1000]}') from exc
    if 'error' in answer:raise ValueError(answer['error'])
    return answer['result']


def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=('prepare','serve','validate','submit','status','confirm'))
    parser.add_argument('--run',type=Path,required=True);parser.add_argument('--binary',type=Path)
    parser.add_argument('--control-file',type=Path)
    parser.add_argument('--agent');parser.add_argument('--candidate',type=Path);parser.add_argument('--rationale',default='')
    args=parser.parse_args();root=args.run.resolve()
    if args.command=='prepare':prepare(root,args.binary);return
    if args.command=='serve':
        if args.control_file is None:raise ValueError('--control-file is required for the coordinator')
        serve(root,args.control_file);return
    if args.command=='status':print((root/'leaderboard.json').read_text());return
    if args.command=='confirm':
        if args.control_file is None:raise ValueError('--control-file is required for the coordinator')
        print(json.dumps(call(root,'confirm',{},args.control_file)));return
    if args.candidate is None:raise ValueError('--candidate is required')
    if args.candidate.stat().st_size>2*1024**2:raise ValueError('Candidate file is too large')
    candidate=decode(args.candidate.read_text());normal,identity=canonical(root,candidate)
    if args.command=='validate':print(json.dumps({'valid':True,'candidate_id':identity}));return
    if not args.agent:raise ValueError('--agent is required')
    workspace=(root/'agents'/args.agent).resolve()
    if not args.candidate.resolve().is_relative_to(workspace):raise ValueError('Candidate must be in the submitting agent workspace')
    print(json.dumps(call(root,'submit',{'agent':args.agent,'candidate':normal,'rationale':args.rationale}),indent=2))

if __name__=='__main__':main()
