"""Convenient simulator commands for one search workspace."""
import argparse
import json
import shutil
from pathlib import Path
import sys
import time

from arena import call, canonical, decode, legality, promotion_note
import raid
import transcripts

SLOTS=('head','neck','shoulder','back','chest','wrist','hands','waist','legs','feet','finger1','finger2','trinket1','trinket2',
    'mainhand','offhand','ranged')


def slot_key(value):
    """Accept a slot number (0-16) or name; rings and trinkets share one list."""
    if value is None:return None
    text=str(value).lower().replace(' ','').replace('_','')
    if text.isdigit():
        if not 0<=int(text)<len(SLOTS):raise ValueError('Slot numbers run from 0 (head) to 16 (ranged)')
        text=SLOTS[int(text)]
    aliases={'shoulders':'shoulder','wrists':'wrist','ring':'finger1','ring1':'finger1','ring2':'finger1','finger2':'finger1',
        'trinket':'trinket1','trinket2':'trinket1','mh':'mainhand','oh':'offhand','relic':'ranged'}
    text=aliases.get(text,text)
    if text not in SLOTS:raise ValueError(f'Unknown slot {value}; use one of {", ".join(SLOTS)} or 0-16')
    return text


def matches(entry,search):
    return not search or search.casefold() in json.dumps(entry).casefold()


def compact_item(item):
    keep=('id','name','ilvl','quality','kind','stats','dps','speed','effect_spells','set','unique','profession','faction',
        'random_suffixes','sources','off_hand_only','effect_not_simulated')
    return {key:item[key] for key in keep if item.get(key) not in (None,'',[],{},False)}


def standing(board,name,experiment=False):
    """This agent's place in the raid by best search score, and what happens next.

    In a prompt experiment the raid shows only the agent's own state: its instructions alone describe its situation.
    """
    states=board.get('agent_states') or {name:'Working'};best=board['best'];phase=board.get('phase','raid')
    if experiment and phase=='raid':return {'phase':phase,'state':states.get(name)}
    scored=[agent for agent,state in states.items() if state!='Failed' and board['submissions'].get(agent)]
    ranked=sorted(scored,key=lambda agent:(-best[agent]['mean_dps'],len(board['submissions'][agent]),agent))
    result={'phase':phase,'state':states.get(name),'place':ranked.index(name)+1 if name in ranked else None,
        'agents':len(states),'still_searching':sum(state in ('Starting','Working') for state in states.values()),
        'top':[{'agent':agent,'best_dps':round(best[agent]['mean_dps'],2),'gain':round(best[agent].get('paired_gain',0),2)}
            for agent in ranked[:5]]}
    count=board.get('finalist_count',2)
    if phase=='raid':
        result['rule']=(f'No time limit. When every agent has finished, the top {count} by best score go to sudden death and '
            'everyone else is eliminated.')
    elif phase=='sudden_death':
        result['rule']=('Sudden death: the finalists search on. ./sim rivals shows the other finalists\' raid conversations. '
            'The winner is the finalist whose best build does better on the independent fights.')
        result['finalists']=board.get('finalists',[])
    return result


def rivals(root,workspace,name):
    """Write the other finalists' raid conversations to rivals/ and summarise their raid builds and theories.

    Everything shown stops where sudden death began; what the finalists do afterwards stays hidden.
    """
    record=decode((root/'sudden-death.json').read_text()) if (root/'sudden-death.json').exists() else {}
    stage=decode((root/'winner-stage.json').read_text()) if (root/'winner-stage.json').exists() else {}
    # The round's winner, in its stage, reads the other finalists' whole searches, sudden death included.
    winner=stage.get('winner')==name
    others=stage['rivals'] if winner else (record.get('rivals') or {}).get(name)
    if not others:raise ValueError('Only sudden-death finalists can read the other finalists\' conversations')
    if isinstance(others,str):others=[others]
    started=stage['started_at'] if winner else record['started_at']
    board=decode((root/'leaderboard.json').read_text())
    theories=decode((root/'theories.json').read_text()) if (root/'theories.json').exists() else {}
    folder=workspace/'rivals';folder.mkdir(exist_ok=True)
    result=[]
    for other in others:
        source=transcripts.snapshot(root,other,started)
        output=folder/(f'{other}-whole.md' if winner else f'{other}.md')
        if not output.exists():shutil.copyfile(source,output)
        raid_best=(board.get('raid_best') or {}).get(other) or board['best'][other]
        scored=[{'candidate_id':row['candidate_id'][:12],'gain':round(row['paired_gain'],2),'mean_dps':round(row['mean_dps'],2),
            'note':row.get('rationale',''),'candidate_file':row['candidate_file']}
            for row in board['submissions'][other].values() if winner or row.get('phase','raid')=='raid']
        result.append({'rival':other,'conversation':str(output),'characters':output.stat().st_size,
            'raid_best':{key:raid_best.get(key) for key in ('mean_dps','paired_gain','candidate_file')},
            **({'final_best':{key:board['best'][other].get(key) for key in ('mean_dps','paired_gain','candidate_file')}} if winner else {}),
            'theories':[entry['text'] for entry in theories.get('history',[])
                if entry.get('agent')==other and entry.get('recorded_at','')<started][-8:],
            'scored':sorted(scored,key=lambda row:-row['gain'])[:25]})
    if winner:
        return {'rivals':result,'note':('These are the other finalists\' whole searches, raid and sudden death: their conversations, '
            'scored builds and theories. Candidate files are readable.')}
    return {'rivals':result,
        'note':('These are the other finalists\' conversations, builds and theories from the raid, as they stood when sudden death '
            'began. They do not change: what the finalists do in sudden death, yours included, stays hidden. Candidate files are readable.')}


def time_left(root):
    """The time left in the current phase, as a sentence, or None when it has no limit."""
    try:state=decode((root/'arena.json').read_text())
    except (OSError,ValueError):return None
    at=state.get('deadline')
    if not isinstance(at,(int,float)):return None
    phase=str(state.get('phase','phase')).replace('_',' ')
    left=at-time.time()
    return f'{left/60:.1f} minutes left in this {phase}' if left>0 else f'Time is up for this {phase}'


def emit(root,result,indent=2):
    """Print a result, with the time left in the phase when it has a limit."""
    if isinstance(result,dict):
        left=time_left(root)
        if left:result={**result,'time_left':left}
    print(json.dumps(result,indent=indent))


def main():
    parser=argparse.ArgumentParser(description='Score and inspect builds in the current simulator search.')
    parser.add_argument('workspace',type=Path)
    parser.add_argument('command',choices=('score','validate','status','gear','enchants','consumes','buffs','races','options',
        'report','theory','finish','rivals'))
    parser.add_argument('value',nargs='?')
    parser.add_argument('--note',default='')
    parser.add_argument('--limit',type=int,default=10,help='number of recent status results to show')
    parser.add_argument('--offset',type=int,default=0,help='skip this many recent status results')
    parser.add_argument('--plateau',action='store_true',help='finish: no build above the starting one was found (implied when none was)')
    parser.add_argument('--sort',help='gear: sort by this stat (e.g. AttackPower, SpellPower, Agility) instead of item level')
    parser.add_argument('--search',help='gear, enchants, consumes: only entries whose text contains this')
    parser.add_argument('--top',type=int,default=40,help='gear, enchants, consumes: entries to show')
    args=parser.parse_args();workspace=args.workspace.resolve();root=workspace.parent.parent
    name=workspace.name
    if args.command=='report':
        if not args.value:raise ValueError('Describe the APL idea and the modeling limitation')
        emit(root,call(root,'report',{'agent':name,'message':args.value}));return
    if args.command=='theory':
        if not args.value:raise ValueError('State your current theory of what limits this build and how you are testing it')
        emit(root,call(root,'theory',{'agent':name,'theory':args.value}));return
    if args.command=='rivals':
        print(json.dumps(rivals(root,workspace,name),indent=1));return
    if args.command=='finish':
        result=call(root,'finish',{'agent':name,'plateau':args.plateau,'reason':args.note})
        emit(root,result)
        if not result['finished']:sys.exit(1)
        return
    catalog_commands=('gear','enchants','consumes','buffs','races','options')
    if args.command in catalog_commands:
        catalog=decode((root/'catalog.json').read_text());rules=decode((root/'rules.json').read_text())
        current=decode((workspace/'candidate.json').read_text()) if (workspace/'candidate.json').exists() else {}
        baseline=decode((root/'baseline-candidate.json').read_text())
        equipment=current.get('equipment',baseline['equipment'])
    if args.command=='gear':
        slot=slot_key(args.value)
        if slot is None:
            names={item['id']:item['name'] for options in catalog['slots'].values() for item in options}
            print(json.dumps({'equipped':[{'slot':index,'name':SLOTS[index],**({'item':names.get(entry['id'],entry['id']),**entry} if entry.get('id') else {})}
                for index,entry in enumerate(equipment)],'items_per_slot':{key:len(value) for key,value in catalog['slots'].items()},
                'excluded_by_policy':catalog.get('excluded_counts',{}),
                'usage':'./sim gear SLOT [--sort STAT] [--search TEXT] [--top N]; rings and trinkets share finger1 and trinket1'},indent=1));return
        options=[item for item in catalog['slots'].get(slot,[]) if matches(item,args.search)]
        if args.sort:options.sort(key=lambda item:-item.get('stats',{}).get(args.sort,0))
        print(json.dumps({'slot':slot,'matching':len(options),'shown':min(args.top,len(options)),
            'items':[compact_item(item) for item in options[:args.top]],
            'suffix_names':{str(i):catalog['suffix_names'].get(str(i)) for item in options[:args.top] for i in item.get('random_suffixes',[])}},indent=1));return
    if args.command=='enchants':
        slot=args.value and str(args.value).lower()
        if slot in ('mainhand','offhand','14','15','2h','twohand'):slot='weapon'
        elif slot is not None and slot not in ('weapon','shield'):slot=slot_key(slot)
        if slot is None:
            print(json.dumps({'enchant_slots':{key:len(value) for key,value in catalog['enchants'].items()},'usage':'./sim enchants SLOT|weapon|shield'},indent=1));return
        rows=[row for row in catalog['enchants'].get(slot,[]) if matches(row,args.search)]
        print(json.dumps({'slot':slot,'matching':len(rows),'enchants':rows[:args.top]},indent=1));return
    if args.command=='consumes':
        kind=args.value
        if kind is None:
            print(json.dumps({'current':current.get('consumables',baseline['consumables']),'types':{key:len(value) for key,value in catalog['consumables'].items()},
                'fields':'flaskId, foodId, elixirIds[], extraIds[], explosiveId, conjuredId, potions[], resourcePotId, offensivePotId, defensivePotId, mhImbueId, ohImbueId, mhWeaponImbueId, ohWeaponImbueId',
                'usage':'./sim consumes TYPE [--search TEXT]; consumables in the same group do not stack, and only one flask applies'},indent=1));return
        rows=[row for row in catalog['consumables'].get(kind,[]) if matches(row,args.search)]
        print(json.dumps({'type':kind,'matching':len(rows),'consumables':rows[:args.top]},indent=1));return
    if args.command=='buffs':
        buffs=current.get('buffs',baseline['buffs']);party=current.get('party',baseline['party'])
        size=raid.size_of(rules.get('raid_size') or rules.get('roster'))
        print(json.dumps({'current':buffs,
            'problems':raid.validate(buffs,size,party,rules.get('class'),rules.get('spec')),
            'rules':raid.describe(size,party,rules.get('spec')),
            'fields':{section:{field:{'usual provider':provider} for field,(provider,group,role) in table.items()}
                for section,table in raid.SECTIONS.items()}},indent=1));return
    if args.command=='races':
        print(json.dumps({'races':catalog['races'],'current':current.get('race',baseline['race']),'professions':catalog['professions'],
            'current_professions':current.get('professions',baseline['professions'])},indent=1));return
    if args.command=='options':
        print(json.dumps({'settable':rules['option_fields'],'current':current.get('options',baseline['options']),
            'values':'enum names are in the class proto, e.g. upstream/proto/hunter.proto'},indent=1));return
    if args.command=='status':
        if args.limit<0 or args.offset<0:raise ValueError('Status limit and offset must be nonnegative')
        board=decode((root/'leaderboard.json').read_text());manifest=decode((root/'manifest.json').read_text())
        rows=list(reversed(list(board['submissions'][name].values())))
        def compact(row):
            return {key:row[key] for key in ('candidate_id','mean_dps','paired_gain','paired_standard_error',
                'candidate_file','result_file','rationale','promotion_eligible','promotion_note','unused_entry_penalty_pct') if key in row}
        theory=decode((root/'theories.json').read_text()).get('agents',{}).get(name) if (root/'theories.json').exists() else None
        emit(root,{'baseline_dps':board['baseline_dps'],'best':compact(board['best'][name]),
            'theory':theory['text'] if theory else None,'arena':standing(board,name,bool(manifest.get('prompt_experiment'))),
            'evaluations_used':len(rows),'offset':args.offset,'limit':args.limit,
            'has_more':args.offset+args.limit<len(rows),
            'evaluations':[compact(row) for row in rows[args.offset:args.offset+args.limit]]});return
    path=Path(args.value or 'candidate.json').resolve()
    if not path.is_relative_to(workspace):raise ValueError('Candidate must be in the current workspace')
    if path.stat().st_size>2*1024**2:raise ValueError('Candidate file is too large')
    candidate=decode(path.read_text());candidate,identity=canonical(root,candidate)
    if args.command=='validate':
        # The engine's legality check (gear policy, professions, swaps) is what scoring runs first.
        problems=legality(root,candidate)
        if problems:raise ValueError('Not a legal character: '+'; '.join(problems))
        note=promotion_note(candidate)
        print(json.dumps({'valid':True,'candidate_id':identity,'promotion_eligible':not bool(note),'promotion_note':note}));return
    result=call(root,'submit',{'agent':name,'candidate':candidate,'rationale':args.note})
    emit(root,result)


if __name__=='__main__':
    try:main()
    except (ValueError,OSError) as exc:
        print(f'Simulator: {exc}',file=sys.stderr);sys.exit(1)
