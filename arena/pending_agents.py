#!/usr/bin/env python3
"""List real subagents still to be started for ready DPS-suite workspaces: round leaders first, then agents."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from collect_prompt_results import collect as collect_prompt_results


def pending(suite):
    state=json.loads((suite/'suite-state.json').read_text());groups=[];seen=set()
    def collect(build,root,round_index):
        if root in seen or not (root/'endpoint.json').exists():return
        seen.add(root);manifest=json.loads((root/'manifest.json').read_text());records_path=root/'subagents.json'
        records=json.loads(records_path.read_text()) if records_path.exists() else []
        started={entry['workspace'] for entry in records if entry.get('status')=='fulfilled'}
        waiting=[]
        run_id=hashlib.sha256(root.name.encode()).hexdigest()[:6]
        leader=root/'leader'/'task.txt'
        if 'leader' not in started and leader.exists() and not (root/'summary.json').exists():
            waiting.append({'build':build,'round':round_index,'workspace':'leader','role':'leader',
                'name':f'DPS-{build}-r{round_index:02d}-leader-{run_id}','root':str(root),'task':str(leader),
                'model':manifest['model'],'reasoning':manifest['reasoning']})
        # Agent tasks are final once the leader's prompts (or the suggested plan) are in; older runs lack the flag.
        for index in range(1,len(manifest['agents'])+1) if manifest.get('tasks_ready',True) else ():
            workspace=f'agent-{index:02d}';task=root/'agents'/workspace/'task.txt'
            if workspace not in started and task.exists():
                waiting.append({'build':build,'round':round_index,'workspace':workspace,'role':'agent',
                    'name':f'DPS-{build}-r{round_index:02d}-{index:02d}-{run_id}',
                    'root':str(root),'task':str(task),'model':manifest['model'],'reasoning':manifest['reasoning']})
        if waiting:groups.append((-len(started),build,waiting))
    for build,item in state['builds'].items():
        if item['state'] in ('Working','Leader writing prompts') and item.get('run'):
            collect(build,suite.parent/item['run'],item['round'])
    references_path=suite/'references.json'
    references=json.loads(references_path.read_text()) if references_path.exists() else {}
    for path in sorted((suite/'reference-shards').glob('*.json')):
        references.update(json.loads(path.read_text()))
    for build,path in references.items():
        root=Path(path);status_path=root/'status.json';manifest_path=root/'manifest.json'
        if not status_path.exists() or not manifest_path.exists():continue
        status=json.loads(status_path.read_text());manifest=json.loads(manifest_path.read_text())
        if status.get('state') in ('Running','Evaluating'):
            collect(build,root,manifest.get('chain_round') or 1)
    jobs=[job for _,_,group in sorted(groups) for job in group]
    return sorted(jobs,key=lambda job:job['role']!='leader')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('suite',type=Path);args=parser.parse_args()
    suite=args.suite.resolve()
    try:
        result=collect_prompt_results(suite)
        tracking={'state':'ok',**result}
    except (OSError,ValueError,KeyError,TypeError) as exc:
        tracking={'state':'error','message':str(exc)}
    status=suite/'prompt-tracker-status.json';temporary=suite/'prompt-tracker-status.tmp'
    temporary.write_text(json.dumps(tracking)+'\n');os.replace(temporary,status)
    print(json.dumps(pending(suite)))


if __name__=='__main__':main()
