#!/usr/bin/env python3
"""Coordinate themed DPS searches; the calling assistant launches the real subagents."""
import argparse
import asyncio
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

HERE=Path(__file__).resolve().parent
# A suite pauses while this file exists in its root: builds and rounds already under way finish, and no new ones start.
PAUSE_FILE='pause.json'
sys.path.insert(0,str(HERE))
import profiles as profile_store
from run_record import RunRecord,atomic_json,process_identity,utc_now
from search import RUNS,binary_path,configure_affinity,dashboard


def catalogue():
    """Every DPS build profile."""
    result={}
    for key in profile_store.keys():
        profile=profile_store.load(key);player=profile['request']['raid']['parties'][0]['players'][0]
        result[key]={'build':key,'class':player['class'].removeprefix('Class'),'race':str(player['race']).removeprefix('Race')}
    return result


class Suite:
    def __init__(self,root,args,engine,catalog):
        self.root=root;self.args=args;self.engine=engine;self.record=RunRecord(root)
        policy_path=root/'stop-policy.json'
        if not policy_path.exists():
            atomic_json(policy_path,{'default':{'unconfirmed_rounds':args.unconfirmed_rounds,
                'stop_on_statistical_plateau':args.stop_on_statistical_plateau},'builds':{}})
        self.shared_root=args.shared_suite.resolve() if args.shared_suite else None
        self.run_prefix=self.shared_root.name if self.shared_root else root.name
        self.builds={key:{**value,'state':'Queued','round':0,'run':None,'baseline_dps':None,
                          'gain_dps':None,'gain_pct':None,'upper_dps':None,'reason':''}
                     for key,value in catalog.items()}
        self.references=dict(item.split('=',1) for item in args.reference)
        atomic_json(root/'references.json',self.references)
        for key,path in self.references.items():
            if key not in self.builds:raise ValueError(f'Unknown reference build: {key}')
            self.builds[key].update(state='Tracked separately',run=Path(path).name,reason='Tracked by its own search')
        for key in args.stopped:
            if key not in self.builds:raise ValueError(f'Unknown stopped build: {key}')
            self.builds[key].update(state='Stopped · small gains',reason='Stopped after independent comparison')
        self.queue=asyncio.Queue()
        selected=set(args.builds.split(',')) if args.builds else set(catalog)
        unknown=selected-set(catalog)
        if unknown:raise ValueError(f'Unknown or non-DPS builds: {sorted(unknown)}')
        self.selected=selected
        if args.input:
            if len(selected)!=1:raise ValueError('A custom starting request requires exactly one selected build')
            player=json.loads(args.input.read_text())['raid']['parties'][0]['players'][0]
            self.builds[next(iter(selected))]['race']=str(player['race']).removeprefix('Race')
        if self.shared_root:self.register_delegations()
        for key in self.builds:
            if key not in selected:self.builds[key].update(state='Not selected')
            elif key not in self.references and key not in args.stopped:self.queue.put_nowait(key)
        self.reports=[];self.started=utc_now()
        # Builds whose search is running here; a delegated round is reported by the coordinator that runs it.
        self.running=set()
        self.pause_files={RUNS/self.run_prefix/PAUSE_FILE,root/PAUSE_FILE}
        atomic_json(root/'manifest.json',{'format':'dps-agent-suite-v1','created_at':self.started,
            'builds':list(catalog),'excluded_tanks':True,'agents_per_build':args.agents,
            'parallel_builds':args.parallel_builds,'threads_per_build':args.threads_per_build,
            'fights':args.fights,'confirm_fights':args.confirm_fights,'min_gain_pct':args.min_gain_pct,
            'theme_preserved':True,'model':args.model,'reasoning':args.reasoning,
            'combination_lead':args.combination_lead,'race_map':args.race_map,'leader':args.leader,
            'elimination_minutes':args.elimination_minutes,'survivors':args.survivors,'pause_control':'after-round-v1'})
        self.record.status('Running','Starting DPS build searches')
        self.publish()

    def register_delegations(self):
        """Reserve queued builds while the original coordinator is stopped."""
        if self.shared_root.parent!=RUNS.resolve() or self.shared_root==self.root:
            raise ValueError('Shared suite must be a different run directory')
        if not self.args.shared_pid:raise ValueError('The original coordinator PID is required')
        proc=Path('/proc')/str(self.args.shared_pid)
        state=next((line for line in (proc/'status').read_text().splitlines() if line.startswith('State:')),'')
        command=(proc/'cmdline').read_bytes().split(b'\0')
        if not state.startswith('State:\tT') or str(self.shared_root).encode() not in command:
            raise ValueError('The original suite coordinator must be stopped during reservation')
        if not self.args.builds or self.args.reference or self.args.stopped:
            raise ValueError('A shared suite requires explicit builds without references or stopped builds')
        source=json.loads((self.shared_root/'suite-state.json').read_text())['builds']
        manifest=json.loads((self.shared_root/'manifest.json').read_text())
        settings={'agents_per_build':self.args.agents,'fights':self.args.fights,
            'confirm_fights':self.args.confirm_fights,'min_gain_pct':self.args.min_gain_pct,
            'model':self.args.model,'reasoning':self.args.reasoning}
        if any(manifest.get(key)!=value for key,value in settings.items()):
            raise ValueError('Shared suite settings differ from the original suite')
        registry=self.shared_root/'delegations.json'
        entries=json.loads(registry.read_text()) if registry.exists() else {}
        for key in self.selected:
            item=source.get(key,{})
            if key in entries or item.get('state')!='Queued' or item.get('run'):
                raise ValueError(f'Build is already assigned or started: {key}')
            if (RUNS/f'{self.run_prefix}--{key}-r01').exists():
                raise ValueError(f'Build already has a run directory: {key}')
            entries[key]={'owner':str(self.root),'process':process_identity()}
        atomic_json(registry,entries)

    def sync_references(self):
        reference_file=self.root/'references.json'
        try:self.references=json.loads(reference_file.read_text())
        except (OSError,ValueError):pass
        for key,path in self.references.items():
            if key not in self.builds:continue
            self.builds[key]['run']=Path(path).name
            root=Path(path);status=root/'status.json';summary=root/'summary.json'
            try:
                if summary.exists():
                    data=json.loads(summary.read_text());winner=data.get('winner')
                    state=('Stopped · no confirmed gain' if data.get('stop_reason')=='no_confirmed_improvement' else
                           'Stopped · small gains' if data.get('plateau') else 'Round complete · tracked separately')
                    self.builds[key].update(state=state,baseline_dps=data['baseline']['mean_dps'],
                        gain_dps=winner['paired_gain'] if winner else 0,
                        gain_pct=(100*winner['paired_gain']/data['baseline']['mean_dps']) if winner else 0)
                elif status.exists():
                    state=json.loads(status.read_text()).get('state','Unknown')
                    if state in ('Running','Evaluating'):self.builds[key]['state']='Running separately'
            except (OSError,ValueError,KeyError):pass

    def publish(self):
        self.sync_references()
        rows=[]
        for item in self.builds.values():
            rows.append({'build':item['build'],'class':item['class'],'state':item['state'],
                'round':item['round'] or '—','baseline':round(item['baseline_dps'],3) if item['baseline_dps'] is not None else '—',
                'gain':round(item['gain_dps'],3) if item['gain_dps'] is not None else '—',
                'gain_pct':round(item['gain_pct'],3) if item['gain_pct'] is not None else '—',
                'upper':round(item['upper_dps'],3) if item['upper_dps'] is not None else '—',
                'run':item['run'],'reason':item['reason']})
        def col(key,label,**extra):return {'key':key,'label':label,**extra}
        profiles='profiles' if self.args.race_map else 'damage builds'
        display={'title':'DPS build search','subtitle':f"{len(self.builds)} {profiles} · {self.args.agents} agents per build · five-minute fights · fixed gear",
            'note':'Stopping rules are configurable per build; no stopping rule proves a global optimum. Tank builds are excluded.',
            'charts':[],'tables':[{'title':'Damage-build progress','rows':rows,'columns':[
                col('build','Build'),col('class','Class'),col('state','Status'),col('round','Round'),
                col('baseline','Baseline DPS'),col('gain','Confirmed Δ'),col('gain_pct','Gain %'),
                col('upper','Largest upper bound'),col('run','Dashboard',link_run=True),col('reason','Notes')]},
                {'title':'APL modeling reports','rows':self.reports,'columns':[col('build','Build'),col('agent','Search'),col('report','Report')]}]}
        atomic_json(self.root/'display.json',display)
        atomic_json(self.root/'suite-state.json',{'builds':self.builds,'reports':self.reports,
            'rounds_running':sorted(self.running),'pause_requested':self.pause_requested(),'updated_at':utc_now()})
        if self.shared_root:
            if self.args.reference_shard:
                directory=self.shared_root/'reference-shards';directory.mkdir(exist_ok=True)
                path=directory/(self.root.name+'.json');references={}
            else:
                path=self.shared_root/'references.json';references=json.loads(path.read_text())
            for key in self.selected:
                if self.builds[key]['run']:references[key]=str(RUNS/self.builds[key]['run'])
            atomic_json(path,references)

    def pause_requested(self):
        return any(path.exists() for path in self.pause_files)

    async def wait_while_paused(self,key=None,round_index=None):
        """Hold a worker before its next build or round while the suite is paused."""
        if not self.pause_requested():return
        item=self.builds.get(key);saved=(item['state'],item['reason']) if item else None
        if item:item.update(state='Paused',reason=f'Round {round_index} starts when the suite resumes')
        self.publish();self.record.event('paused',build=key,round=round_index)
        while self.pause_requested():await asyncio.sleep(2)
        if item:item.update(state=saved[0],reason=saved[1])
        self.publish();self.record.event('resumed',build=key,round=round_index)

    async def run_round(self,key,item,round_index,run,command):
        proc=await asyncio.create_subprocess_exec(*command,stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,limit=8*1024*1024)
        tail=[]
        async for raw in proc.stdout:
            line=raw.decode(errors='replace').rstrip();tail.append(line);tail=tail[-20:]
            try:event=json.loads(line)
            except ValueError:continue
            kind=event.get('event')
            if kind=='delegated_wait':
                self.running.discard(key);self.publish()
            elif kind=='search_started':
                item.update(state='Working',baseline_dps=event['baseline_dps']);self.publish()
                self.record.event('agents_needed',suite=str(self.root),build=key,round=round_index,run=str(run),
                    agents=self.args.agents,model=self.args.model,reasoning=self.args.reasoning)
            elif kind=='leader_needed':
                item.update(state='Leader writing prompts');self.publish()
                self.record.event('leader_needed',suite=str(self.root),build=key,round=round_index,run=str(run),task=event.get('task'),
                    model=self.args.model,reasoning=self.args.reasoning)
            elif kind in ('agent_eliminated','leader_nudge','leader_fallback'):
                self.record.event(kind,build=key,round=round_index,run=str(run),
                    **{k:v for k,v in event.items() if k in ('agent','message','reason','best_dps','gain','survivors')})
            elif kind=='agent_report':
                message=event.get('message','');agent=event.get('agent','')
                self.reports.append({'build':key,'agent':agent,'report':message});self.publish()
                self.record.event('agent_report',build=key,round=round_index,agent=agent,message=message,run=str(run))
        return await proc.wait(),tail

    async def search_build(self,key):
        item=self.builds[key];previous=None;round_index=0
        while True:
            round_index+=1;run=RUNS/f'{self.run_prefix}--{key}-r{round_index:02d}'
            await self.wait_while_paused(key,round_index)
            profile=self.args.race_map.get(key,{})
            prompts=profile.get('prompts',self.args.prompts);start_input=profile.get('input',self.args.input)
            seed_base=profile.get('seed_base',self.args.seed_base);focus=profile.get('focus',self.args.focus)
            command=[sys.executable,'-u',str(HERE/'search.py'),'--build',profile.get('build',key),
                '--agents',str(self.args.agents),'--parallel',str(self.args.agents),'--threads',str(self.args.threads_per_build),
                '--fights',str(self.args.fights),'--confirm-fights',str(self.args.confirm_fights),
                '--min-gain-pct',str(self.args.min_gain_pct),'--allow-plateau','--preserve-theme',
                '--external-agents','--model',self.args.model,'--reasoning',self.args.reasoning,
                '--binary',str(self.engine),'--run',str(run)]
            command+=['--prompts',str(prompts)] if prompts else ['--challenge']+(['--leader'] if self.args.leader else [])
            if self.args.elimination_minutes:command+=['--elimination-minutes',str(self.args.elimination_minutes)]
            if self.args.survivors is not None:command+=['--survivors',str(self.args.survivors)]
            if focus:command+=['--focus',focus]
            if self.args.combination_lead:command.append('--combination-lead')
            if self.shared_root:command+=['--delegation-owner',str(self.root)]
            if seed_base is not None:command+=['--seed',str(seed_base+(round_index-1)*2_000_000)]
            if previous:command+=['--continue-from',str(previous)]
            else:
                command.append('--series')
                if start_input:command+=['--input',str(start_input)]
                if self.args.candidate:command+=['--candidate',str(self.args.candidate)]
            self.running.add(key);item.update(state='Preparing',round=round_index,run=run.name,reason='');self.publish()
            try:code,tail=await self.run_round(key,item,round_index,run,command)
            finally:
                self.running.discard(key);self.publish()
            summary_path=run/'summary.json'
            if not summary_path.exists():
                item.update(state='Failed',reason='Search exited before a completed comparison');self.publish()
                self.record.event('build_failed',build=key,round=round_index,exit_code=code,run=str(run),detail='\n'.join(tail)[-4000:]);return
            summary=json.loads(summary_path.read_text());winner=summary.get('winner');baseline=summary['baseline']['mean_dps']
            if not summary.get('searches_finished'):
                item.update(state='Incomplete',reason='At least one search did not finish');self.publish()
                self.record.event('build_failed',build=key,round=round_index,exit_code=code,run=str(run),detail='A search did not finish');return
            upper=max(row['familywise_upper_bound'] for row in summary['confirmed'].values())
            gain=winner['paired_gain'] if winner else 0.0
            item.update(baseline_dps=baseline,gain_dps=gain,gain_pct=100*gain/baseline,
                upper_dps=upper,reason='Independent comparison of selected finalists')
            plateau=summary.get('plateau') is True
            reason=summary.get('stop_reason')
            item['state']=('Stopped · no confirmed gain' if reason=='no_confirmed_improvement' else
                           'Stopped · small gains' if plateau else 'Continuing')
            self.publish()
            self.record.event('round_completed',build=key,round=round_index,run=str(run),plateau=plateau,
                statistical_plateau=summary.get('statistical_plateau'),stop_reason=reason,
                baseline_dps=baseline,gain_dps=gain,gain_pct=100*gain/baseline,
                max_adjusted_upper_dps=upper,threshold_dps=summary.get('practical_threshold_dps'),winner=winner)
            if plateau:return
            previous=run

    async def worker(self):
        while True:
            if not self.queue.empty():await self.wait_while_paused()
            try:key=self.queue.get_nowait()
            except asyncio.QueueEmpty:return
            try:await self.search_build(key)
            except Exception as exc:
                self.builds[key].update(state='Failed',reason=str(exc));self.publish()
                self.record.event('build_failed',build=key,detail=str(exc))
            finally:self.queue.task_done()

    async def run(self):
        url=dashboard(self.root,self.args.port)
        self.record.event('suite_started',run=str(self.root),dashboard=url,builds=len(self.builds),
            queued=self.queue.qsize(),parallel_builds=self.args.parallel_builds,
            agents_per_build=self.args.agents,min_gain_pct=self.args.min_gain_pct)
        await asyncio.gather(*(self.worker() for _ in range(self.args.parallel_builds)))
        failures=[key for key,value in self.builds.items() if value['state'] in ('Failed','Incomplete')]
        self.record.status('Incomplete' if failures else 'Completed',
            'Some damage builds need attention' if failures else 'Selected damage builds finished; separately tracked builds may continue')
        self.publish();self.record.event('suite_finished',run=str(self.root),failures=failures)
        if failures:raise RuntimeError('Some damage-build searches failed; see the suite dashboard')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path);parser.add_argument('--builds',help='comma-separated DPS build keys; default all')
    parser.add_argument('--shared-suite',type=Path,help='reserve selected queued builds in an existing suite')
    parser.add_argument('--shared-pid',type=int,help='stopped original coordinator PID, required with --shared-suite')
    parser.add_argument('--reference-shard',action='store_true',help='write this coordinator’s references separately')
    parser.add_argument('--reference',action='append',default=[],help='BUILD=/path/to/separately/managed/run')
    parser.add_argument('--stopped',action='append',default=[],help='build already stopped after a small-gain check')
    parser.add_argument('--agents',type=int,default=6);parser.add_argument('--parallel-builds',type=int,default=5)
    parser.add_argument('--threads-per-build',type=int,default=4);parser.add_argument('--fights',type=int,default=1000)
    parser.add_argument('--confirm-fights',type=int,default=5000);parser.add_argument('--min-gain-pct',type=float,default=.25)
    parser.add_argument('--unconfirmed-rounds',type=int,default=1,help='stop after this many consecutive rounds without a confirmed gain; 0 disables')
    parser.add_argument('--stop-on-statistical-plateau',action=argparse.BooleanOptionalAction,default=True)
    parser.add_argument('--model',default='openai-codex/gpt-6.1-terra');parser.add_argument('--reasoning',default='high')
    parser.add_argument('--port',type=int,default=8767);parser.add_argument('--cpus')
    parser.add_argument('--binary',type=Path,help='prebuilt arena simulator')
    parser.add_argument('--prompts',type=Path,help='JSON array of one prompt per agent instead of chosen competitive prompts')
    parser.add_argument('--input',type=Path,help='starting RaidSimRequest for a single selected build')
    parser.add_argument('--candidate',type=Path,help='candidate overrides for the starting request')
    parser.add_argument('--seed-base',type=int,help='search seed of round 1; later rounds add 2,000,000 per round')
    parser.add_argument('--focus',help='extra instruction added to every task')
    parser.add_argument('--combination-lead',action='store_true',help='the last agent of each round merges the others\' compatible gains')
    parser.add_argument('--leader',action=argparse.BooleanOptionalAction,default=True,help='a leader agent writes each round\'s prompts and messages its agents')
    parser.add_argument('--elimination-minutes',type=float,default=15,help='shut down the working agent with the lowest best DPS at this interval; 0 disables')
    parser.add_argument('--survivors',type=int,help='stop eliminating at this many agents per build (default half, at least two)')
    parser.add_argument('--race-map',type=Path,help='JSON object of profile keys to {build, race, input, prompts, seed_base, focus}')
    args=parser.parse_args()
    try:
        if min(args.agents,args.parallel_builds,args.threads_per_build)<1 or args.unconfirmed_rounds<0:
            raise ValueError('Agent and concurrency counts must be positive; unconfirmed rounds cannot be negative')
        cores=configure_affinity(args.cpus)
        if args.threads_per_build*args.parallel_builds>len(cores):raise ValueError('Build workers exceed the available CPU allocation')
        engine=binary_path(args.binary,cores);RUNS.mkdir(parents=True,exist_ok=True)
        args.race_map=json.loads(args.race_map.read_text()) if args.race_map else {}
        catalog=({key:{'build':key,'class':entry.get('class','Warrior'),'race':entry['race']} for key,entry in args.race_map.items()}
                 if args.race_map else catalogue())
        root=args.run.resolve() if args.run else RUNS/f'dps-suite-{datetime.now().strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(2)}'
        if root.parent!=RUNS.resolve():raise ValueError(f'Run directory must be a direct child of {RUNS}')
        root.mkdir(exist_ok=False)
        asyncio.run(Suite(root,args,engine,catalog).run())
    except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print(f'DPS suite: {exc}',file=sys.stderr);sys.exit(1)


if __name__=='__main__':main()
