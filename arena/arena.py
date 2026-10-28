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
import candidate as candidates
import raid
from build_identity import anchored,validate_talents,validate_actions,validate_forbidden

FIGHTS=1000
# States in which an agent's search has ended. An eliminated agent was shut down for the arena's lowest best DPS.
TERMINAL=('Finished','Failed','Timed out','Eliminated')
# How often the evaluator checks whether an elimination is due, and the limits on leader messages to one agent.
ELIMINATION_CHECK_SECONDS=30
NUDGES_PER_AGENT=3
NUDGE_SPACING_SECONDS=300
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
    agents=settings.get('agents',['agent-01']);fights=settings.get('fights',FIGHTS);budget=settings.get('budget')
    player=base['raid']['parties'][0]['players'][0]
    trees=decode((root/'talents.json').read_text())
    identity=settings.get('identity')
    if identity and settings.get('preserve_theme',True):
        identity=anchored(identity,settings.get('theme_anchor') or identity['anchor_talents'],settings.get('tree_slack',identity.get('tree_slack',3)))
    else:identity=None
    rules={'class':player['class'],'spec':candidates.spec_key(player),
        'duration_seconds':base['encounter']['duration'],'duration_variation':base['encounter'].get('durationVariation',0),
        'fights_per_candidate':fights,'candidate_budget_per_agent':budget,'agents':list(agents),
        'tree_names':[tree['name'] for tree in trees],'identity':identity,
        'roster':settings.get('roster') or dict(raid.ROSTER_20),
        'option_fields':list(candidates.OPTION_FIELDS.get(player['class'],())),
        'scope':'Gear, enchants, consumables, race, professions, raid buffs within the roster, class options, talents and the APL '
            'are free within the rules; the encounter, roster, distance and reaction time are fixed.'}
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
        'min_gain_pct':settings.get('min_gain_pct'),'allow_plateau':bool(settings.get('allow_plateau',False)),
        'threads':settings.get('threads',20),'budget':budget,'agents':agents,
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


def canonical(root,candidate):
    """Normalize a candidate against the starting build and check every rule the engine does not."""
    original=decode((root/'baseline-candidate.json').read_text());rules=decode((root/'rules.json').read_text())
    result=candidates.merge(original,candidate)
    rotation=result['rotation']
    if not isinstance(rotation,dict) or rotation.get('type')!='TypeAPL':raise ValueError('A native TypeAPL rotation is required')
    if rotation_size(rotation)>20000:raise ValueError('APL is too large')
    validate_forbidden(rules.get('identity'),rotation)
    result['talents']=talents(root,result['talents'])
    validate_talents(rules.get('identity'),result['talents'],rules.get('tree_names'))
    unknown=set(result['options'])-set(rules['option_fields'])
    if unknown:raise ValueError(f"These class options are part of the scenario, not choices: {', '.join(sorted(unknown))}. "
        f"Settable: {', '.join(rules['option_fields']) or 'none'}")
    problems=raid.validate(result['buffs'],rules['roster'],result['party'],rules['class'])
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
    """One worker owns evaluation, budgets, the ledger and run-record writes."""
    def __init__(self,root):
        self.root=root;self.record=RunRecord(root);self.manifest=decode((root/'manifest.json').read_text())
        self.base=decode((root/'base-request.json').read_text());self.rules=decode((root/'rules.json').read_text())
        self.agents=self.manifest['agents'];self.fights=self.manifest['fights']
        self.confirm_fights=self.manifest.get('confirm_fights',self.fights)
        self.search_seed=self.manifest['search_seed'];self.final_seed=self.manifest['final_seed']
        self.agent_states={agent:'Starting' for agent in self.agents}
        self.engine=root/'engine/arena-sim';self.jobs=queue.Queue();self.cache={};self.submissions={a:{} for a in self.agents}
        self.baseline=None;self.best={};self.confirmed={};self.reports=[];self.native_fights=0;self.started=time.monotonic()
        self.theories={};self.theory_history=[]
        self.elimination=self.manifest.get('elimination') or None
        self.working_since={};self.last_scored={};self.eliminations=[];self.nudges=[];self.leader_reports=[]
        self.last_elimination=None
        self.token=secrets.token_urlsafe(32);self.control_token=secrets.token_urlsafe(32)
        self.finished=threading.Event()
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
        trace_note=prepull_damage_note(result.get('logs','')) if trace_prepull else ''
        if trace_prepull:
            result.pop('logs',None)
            if trace_note:(folder/(label+'-prepull-violation.txt')).write_text(trace_note+'\n')
            atomic_json(output_path,result)
        scores=result.get('raidMetrics',{}).get('dps',{}).get('allValues',[])
        if len(scores)!=count or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in scores):raise ValueError('Incomplete/nonfinite per-fight scores')
        average=statistics.mean(scores)
        if abs(average-result['raidMetrics']['dps']['avg'])>1e-6:raise ValueError('Native mean disagrees with individual fight scores')
        notices=warnings(result)
        if self.baseline_warnings is not None and set(notices)-set(self.baseline_warnings):raise ValueError('New simulator/APL warnings: '+str(sorted(set(notices)-set(self.baseline_warnings))))
        validate_actions(self.rules.get('identity'),result)
        self.native_fights+=count
        return {'mean_dps':average,'standard_error':statistics.stdev(scores)/math.sqrt(count) if count>1 else 0,
            'fights':count,'seed_start':seed,'dps_values':scores,'warnings':notices,'prepull_damage_note':trace_note,
            'seconds':time.monotonic()-started,'result_file':str(output_path),'candidate_id':identity}

    def initialize(self):
        self.record.status('Running','Calibrating the starting build')
        build=self.manifest['build'];fights=self.fights;duration=self.rules['duration_seconds']
        note='Search scores guide exploration; finalists are checked on separate combat seeds. Optional natural-language goals need review beyond DPS.'
        if self.manifest.get('min_gain_pct') is not None:note+=f" Stop when the finalists' adjusted upper bounds are below {self.manifest['min_gain_pct']}% DPS."
        if self.manifest.get('prompt_mode')=='competitive_claims':note+=' Competitive prompt claims are unverified; only simulator scores are measurements.'
        atomic_json(self.root/'display.json',{'title':f'{build} · simulator search',
            'subtitle':f"{len(self.agents)} independent searches · {fights} fights per candidate · {duration}s encounter · gear, consumables and buffs open",
            'note':note,
            'charts':[{'title':title,'kind':kind,'x':'elapsed_seconds','y':key,'group':'agent'} for title,kind,key in (
                (f'Search DPS · {fights} fights','candidate_result','mean_dps'),('Best search DPS','candidate_result','best_dps'),
                ('Paired search gain · DPS','candidate_result','paired_gain'),('Simulation throughput · fights/s','candidate_result','fights_per_second'),
                (f'Independent confirmation · {self.confirm_fights} fights','confirmation_result','mean_dps'))]})
        self.record.event('arena_started',model=self.manifest['model'],agents=self.agents,fights=self.fights)
        smoke=self.native(self.baseline_candidate,self.baseline_id,self.search_seed,min(8,self.fights),'baseline-smoke')
        if smoke.get('prepull_damage_note'):raise ValueError('Starting build requires review: '+smoke['prepull_damage_note'])
        self.baseline_warnings=smoke['warnings']
        self.baseline=self.native(self.baseline_candidate,self.baseline_id,self.search_seed,self.fights,'search')
        self.cache[self.baseline_id]=self.baseline
        atomic_json(self.root/'baseline-search.json',self.baseline)
        self.record.event('baseline_complete',mean_dps=self.baseline['mean_dps'],standard_error=self.baseline['standard_error'],fights=self.fights,seconds=self.baseline['seconds'])
        self.best={agent:{**{k:v for k,v in self.baseline.items() if k!='dps_values'},'agent':agent,
            'candidate_file':str(self.root/'evaluations'/self.baseline_id/'candidate.json'),
            'paired_gain':0,'paired_standard_error':0,'evaluations_used':0} for agent in self.agents}
        self.publish()
        self.record.status('Running','Waiting for search proposals')

    def publish(self):
        atomic_json(self.root/'leaderboard.json',{'baseline_dps':self.baseline['mean_dps'],'best':self.best,
            'submissions':self.submissions,'agent_states':self.agent_states,'native_fights':self.native_fights,
            'last_scored':self.last_scored,'arena':self.arena_state(),'updated_at':utc_now()})
        atomic_json(self.root/'arena.json',{**self.arena_state(),'nudges':self.nudges,'leader_reports':self.leader_reports})
        display=decode((self.root/'display.json').read_text())
        rows=[]
        for agent in self.agents:
            best=self.best[agent]
            rows.append({'search':agent,'state':self.agent_states[agent],'evaluations':len(self.submissions[agent]),
                'budget':self.manifest['budget'] if self.manifest['budget'] is not None else 'No limit',
                'best_dps':round(best['mean_dps'],3),
                'gain':round(best.get('paired_gain',0),3),'last_scored_at':self.last_scored.get(agent)})
        prompts=[];variations=[];proposals=[]
        extras=decode((self.root/'manifest.json').read_text()).get('prompt_variations',[])
        for index,agent in enumerate(self.agents):
            task=self.root/'agents'/agent/'task.txt'
            prompts.append({'search':agent,'prompt':task.read_text() if task.exists() else 'Preparing'})
            variations.append({'search':agent,'prompt':extras[index] if index<len(extras) and extras[index] else '(none)'})
            for row in self.submissions[agent].values():
                proposals.append({'search':agent,'candidate':row['candidate_id'][:12],'candidate_id':row['candidate_id'],
                    'dps':round(row['mean_dps'],3),'gain':round(row['paired_gain'],3),
                    'se':round(row['paired_standard_error'],3),'eligibility':row.get('promotion_note') or 'Eligible',
                    'changes':summarize(row.get('changes',[]))})
        confirmations=[{'search':agent,'dps':round(row['mean_dps'],3),'fights':row['fights'],
            'gain':round(row['paired_gain'],3),'se':round(row['paired_standard_error'],3),
            'upper':round(row['familywise_upper_bound'],3),
            'confirmed':'Yes' if row['confirmed_improvement'] else 'No'} for agent,row in self.confirmed.items()]
        def table(title,values,columns):
            return {'title':title,'rows':values,'columns':[{'key':key,'label':label} for key,label in columns]}
        display['tables']=[
            table('Search progress · best scores are exploratory',rows,
                (('search','Search'),('state','Status'),('evaluations','Scored'),('budget','Limit'),('best_dps','Best DPS'),('gain','Gain vs baseline'))),
            table('Additional agent prompts',variations,(('search','Search'),('prompt','Additional prompt'))),
            table('Exact tasks sent',prompts,(('search','Search'),('prompt','Task'))),
            table('Latest theories',[{'search':agent,'recorded':entry['recorded_at'],'scored':entry['scored'],
                'theory':entry['text']} for agent,entry in self.theories.items()],
                (('search','Search'),('recorded','Recorded'),('scored','Scored then'),('theory','Theory'))),
            table('APL modeling reports',self.reports,(('search','Search'),('report','Report'))),
            table('Candidates and changes · search bank',proposals,
                (('search','Search'),('candidate','Candidate'),('dps','DPS'),('gain','Δ DPS'),('se','Paired SE'),('eligibility','Promotion'),('changes','Changes'))),
            table('Independent confirmation',confirmations,
                (('search','Search'),('dps','DPS'),('gain','Δ DPS'),('se','Paired SE'),('upper','Adjusted upper'),('fights','Fights'),('confirmed','Confirmed')))]
        atomic_json(self.root/'display.json',display)

    def progress(self,job):
        agent=job['agent'];state=job['state']
        if agent not in self.agents or state not in ('Working','Finished','Failed','Timed out'):
            raise ValueError('Invalid search progress')
        if self.agent_states[agent]=='Eliminated':return {'agent':agent,'state':'Eliminated'}
        if state=='Working':self.working_since.setdefault(agent,time.monotonic())
        self.agent_states[agent]=state;self.record.event('search_status',agent=agent,state=state)
        self.publish()
        if all(value in TERMINAL for value in self.agent_states.values()):self.finished.set()
        return {'agent':agent,'state':state}

    def arena_state(self):
        """Describe the elimination schedule and the eliminations so far."""
        if not self.elimination:return {'elimination':None}
        due=None
        if self.last_elimination is not None and not self.finished.is_set():
            due=time.time()+max(0,self.last_elimination+self.elimination['interval_seconds']-time.monotonic())
        return {'elimination':{**self.elimination,
            'next_at':datetime.fromtimestamp(due,timezone.utc).isoformat() if due else None,
            'survivors':sum(state!='Eliminated' for state in self.agent_states.values()),
            'eliminated':self.eliminations}}

    def eliminate(self,job):
        """Shut down the working agent with the lowest best DPS once an interval has passed.

        Only agents that have worked for a full interval are compared, at least two must still be
        working, and eliminations stop at the survivor floor. Finished agents are safe. Ties go to
        the agent with fewer scored candidates.
        """
        if not self.elimination:return {'eliminated':None,'reason':'No elimination schedule'}
        interval=self.elimination['interval_seconds'];now=time.monotonic()
        if self.last_elimination is None:
            if not self.working_since:return {'eliminated':None,'reason':'No agent is working yet'}
            self.last_elimination=min(self.working_since.values());self.publish()
        if now<self.last_elimination+interval:return {'eliminated':None,'reason':'Not due'}
        survivors=sum(state!='Eliminated' for state in self.agent_states.values())
        working=[agent for agent in self.agents if self.agent_states[agent]=='Working']
        eligible=[agent for agent in working if now-self.working_since.get(agent,now)>=interval]
        if survivors<=self.elimination['floor'] or len(working)<2 or not eligible:
            return {'eliminated':None,'reason':'Survivor floor reached or too few working agents'}
        loser=min(eligible,key=lambda agent:(self.best[agent]['mean_dps'],len(self.submissions[agent]),agent))
        self.last_elimination=now;self.agent_states[loser]='Eliminated'
        best=self.best[loser]
        entry={'agent':loser,'at':utc_now(),'best_dps':best['mean_dps'],'gain':best.get('paired_gain',0),
            'scored':len(self.submissions[loser]),'survivors':survivors-1}
        self.eliminations.append(entry)
        self.record.event('agent_eliminated',**entry)
        self.publish()
        if all(value in TERMINAL for value in self.agent_states.values()):self.finished.set()
        return {'eliminated':loser,**entry}

    def steer(self,job):
        """Record a leader message to one agent as a follow-up prompt and return the agent's subagent ID."""
        agent=job.get('agent');message=job.get('message')
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        if not isinstance(message,str) or not message.strip() or len(message)>1200:
            raise ValueError('A message must contain 1–1200 characters')
        sent=[row for row in self.nudges if row['agent']==agent]
        if len(sent)>=NUDGES_PER_AGENT:raise ValueError(f'{agent} has already received {NUDGES_PER_AGENT} leader messages this round')
        if sent and time.time()-datetime.fromisoformat(sent[-1]['at']).timestamp()<NUDGE_SPACING_SECONDS:
            raise ValueError(f'Wait {NUDGE_SPACING_SECONDS//60} minutes between messages to the same agent')
        message=' '.join(message.split())
        row=self.record.event('leader_nudge',agent=agent,message=message)
        self.nudges.append({'agent':agent,'message':message,'at':row['recorded_at'],'state':self.agent_states[agent]})
        manifest=decode((self.root/'manifest.json').read_text())
        manifest.setdefault('prompt_steering',{}).setdefault(agent,[]).append(message)
        atomic_json(self.root/'manifest.json',manifest)
        identity=None
        try:
            for entry in decode((self.root/'subagents.json').read_text()):
                if entry.get('workspace')==agent and entry.get('status')=='fulfilled':
                    value=entry.get('value');value=json.loads(value) if isinstance(value,str) and value.startswith('{') else value
                    identity=value.get('id') or value.get('agentId') if isinstance(value,dict) else value
        except (OSError,ValueError):pass
        self.publish()
        return {'recorded':True,'agent':agent,'agent_id':identity,'state':self.agent_states[agent]}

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
        count=len(self.submissions[agent]);best=self.best[agent];budget=self.manifest['budget']
        if self.agent_states[agent]=='Eliminated':
            return {'state':'Eliminated','finished':True,'evaluations':count,'best':best,
                'reason':'You were eliminated for the lowest best DPS in the arena; your search has ended.'}
        if job.get('plateau'):
            reason=job.get('reason','')
            if not self.manifest.get('allow_plateau'):raise ValueError('Plateau completion is not enabled')
            if not count or not isinstance(reason,str) or not reason.strip():
                raise ValueError('A scored build and a brief explanation are required to report a plateau')
            self.record.event('agent_plateau',agent=agent,reason=reason.strip()[:4000])
            self.progress({'agent':agent,'state':'Finished'})
            return {'state':'Finished','finished':True,'plateau':True,'evaluations':count,'best':best}
        achieved=count>0 and (bool(self.manifest.get('goal')) or best['mean_dps']>self.baseline['mean_dps'])
        if achieved:
            self.progress({'agent':agent,'state':'Finished'})
            return {'state':'Finished','finished':True,'evaluations':count,'best':best}
        if budget is not None and count>=budget:
            self.progress({'agent':agent,'state':'Failed'})
            return {'state':'Failed','finished':False,'reason':'The supplied score limit was reached without achieving the goal.',
                'evaluations':count,'best':best}
        return {'state':'Working','finished':False,'reason':'No higher-DPS candidate has been scored yet.',
            'evaluations':count,'best':best}

    def submit(self,job):
        agent=job['agent']
        if agent not in self.agents:raise ValueError('Unknown search workspace')
        if self.agent_states[agent]=='Eliminated':
            raise ValueError('You were eliminated for the lowest best DPS in the arena. Your search has ended: stop and report what you found.')
        if self.agent_states[agent] in TERMINAL:raise ValueError('This search has ended')
        if self.agent_states[agent]=='Starting':self.progress({'agent':agent,'state':'Working'})
        candidate,identity=canonical(self.root,job['candidate'])
        if identity in self.submissions[agent]:return {**self.submissions[agent][identity],'duplicate':True}
        budget=self.manifest['budget']
        if budget is not None and len(self.submissions[agent])>=budget:raise ValueError('Agent evaluation budget exhausted')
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
        best=max(raw['mean_dps'],previous_best) if not note else previous_best
        row={k:v for k,v in raw.items() if k!='dps_values'}
        row.update(agent=agent,paired_gain=gain,paired_standard_error=se,paired_lower95=gain-1.96*se,
            paired_upper95=gain+1.96*se,best_dps=best,cached=cached,
            candidate_file=str(self.root/'evaluations'/identity/'candidate.json'),
            evaluations_used=len(self.submissions[agent])+1,budget=self.manifest['budget'],
            fights_per_second=self.fights/raw['seconds'],changes=changes,
            promotion_eligible=not bool(note),promotion_note=note,
            rationale=str(job.get('rationale',''))[:2000])
        self.submissions[agent][identity]=row
        if not note and (agent not in self.best or raw['mean_dps']>self.best[agent]['mean_dps']):self.best[agent]=row
        self.last_scored[agent]=utc_now()
        self.record.event('candidate_result',**row)
        self.publish()
        self.record.status('Running','Waiting for search proposals')
        return row

    def confirm(self):
        self.record.status('Evaluating','Independent confirmation of agent finalists')
        count=self.confirm_fights
        baseline=self.native(self.baseline_candidate,self.baseline_id,self.final_seed,count,'holdout')
        confirmed={};cache={self.baseline_id:baseline}
        alpha=self.manifest.get('confirmation_alpha',.05)
        minimum=self.manifest.get('min_gain_pct')
        coefficient=statistics.NormalDist().inv_cdf(1-alpha/(len(self.agents)*(2 if minimum is not None else 1)))
        for agent in self.agents:
            if self.agent_states[agent]!='Finished':continue
            winner=self.best.get(agent)
            if winner is None:continue
            identity=winner['candidate_id'];candidate=decode(Path(winner['candidate_file']).read_text())
            candidate,observed=canonical(self.root,candidate)
            if observed!=identity:raise ValueError('Finalist candidate no longer matches its evaluated hash')
            if identity not in cache:cache[identity]=self.native(candidate,identity,self.final_seed,count,'holdout')
            raw=cache[identity];diff=[x-y for x,y in zip(raw['dps_values'],baseline['dps_values'])]
            gain=statistics.mean(diff);se=statistics.stdev(diff)/math.sqrt(count)
            row={k:v for k,v in raw.items() if k!='dps_values'}
            scope='two-sided interval' if minimum is not None else 'one-sided lower bound'
            row.update(agent=agent,paired_gain=gain,paired_standard_error=se,
                familywise_lower_bound=gain-coefficient*se,familywise_upper_bound=gain+coefficient*se,
                confirmed_improvement=gain-coefficient*se>0,confirmation_alpha=alpha,
                scope=f'Approximate familywise {100*(1-alpha):g}% {scope} over at most {len(self.agents)} finalists')
            confirmed[agent]=row;self.confirmed[agent]=row
            self.record.event('confirmation_result',**row);self.publish()
        finished=all(state in ('Finished','Eliminated') for state in self.agent_states.values())
        threshold=None if minimum is None else baseline['mean_dps']*minimum/100
        plateau=(finished and len(confirmed)==sum(state=='Finished' for state in self.agent_states.values()) and
                 all(row['familywise_upper_bound']<threshold for row in confirmed.values())) if threshold is not None else None
        result={'complete':True,'baseline':baseline,'confirmed':confirmed,'search_best':self.best,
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
        atomic_json(self.root/'summary.json',result);self.record.status('Completed','Search and independent confirmation saved')
        self.publish()
        return {**result,'baseline':{k:v for k,v in baseline.items() if k!='dps_values'}}

    def worker(self):
        while True:
            task=self.jobs.get()
            if task is None:return
            kind,payload,event,answer=task
            try:
                answer['result']={'submit':self.submit,'report':self.report,'theory':self.theory,'finish':self.finish,
                    'steer':self.steer,'leader_report':self.leader_report,'eliminate':self.eliminate,
                    'progress':self.progress,'confirm':lambda _:self.confirm()}[kind](payload)
            except BaseException as exc:
                answer['error']=str(exc);self.record.event('candidate_failed',agent=payload.get('agent','coordinator'),error=str(exc))
                self.record.status('Running','Waiting for a valid proposal')
            finally:event.set()


def serve(root,control_file):
    if (root/'leaderboard.json').exists():raise ValueError('Existing arena ledger requires explicit recovery, not a budget reset')
    arena=Arena(root)
    try:arena.initialize()
    except BaseException as exc:
        arena.record.status('Failed','Evaluator initialization failed',error=str(exc))
        arena.record.event('failed',error=str(exc));raise
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            kind=self.path.strip('/')
            token=arena.control_token if kind in ('confirm','progress','wait','eliminate') else arena.token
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
                elif kind in ('submit','report','theory','finish','confirm','progress','steer','leader_report','eliminate'):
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
    def eliminator():
        while not arena.finished.wait(ELIMINATION_CHECK_SECONDS):
            event=threading.Event();arena.jobs.put(('eliminate',{},event,{}));event.wait()
    if arena.elimination:threading.Thread(target=eliminator,daemon=True).start()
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
