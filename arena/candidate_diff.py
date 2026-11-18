"""Explain candidate changes relative to the pinned starting build."""
from difflib import SequenceMatcher
import json

SLOTS=('head','neck','shoulders','back','chest','wrists','hands','waist','legs','feet',
       'ring 1','ring 2','trinket 1','trinket 2','main hand','off hand','ranged/relic')


def stable(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)


def _walk(before,after,path,changes):
    if before==after:return
    if isinstance(before,dict) and isinstance(after,dict):
        for key in sorted(before.keys()|after.keys()):
            location=f'{path}/{key}'
            if key not in before:changes.append({'where':location,'before':None,'after':after[key]})
            elif key not in after:changes.append({'where':location,'before':before[key],'after':None})
            else:_walk(before[key],after[key],location,changes)
    elif isinstance(before,list) and isinstance(after,list):
        if len(before)==len(after):
            for index,(old,new) in enumerate(zip(before,after)):_walk(old,new,f'{path}/{index}',changes)
        else:
            matcher=SequenceMatcher(a=[stable(x) for x in before],b=[stable(x) for x in after],autojunk=False)
            for tag,a0,a1,b0,b1 in matcher.get_opcodes():
                if tag=='equal':continue
                if tag=='replace' and a1-a0==b1-b0:
                    for offset in range(a1-a0):_walk(before[a0+offset],after[b0+offset],f'{path}/{a0+offset}',changes)
                else:changes.append({'where':f'{path}[{a0}:{a1}]','before':before[a0:a1],'after':after[b0:b1]})
    else:changes.append({'where':path,'before':before,'after':after})


def compare(before,after,names):
    """Return the differences between two candidates: named gear, enchants and consumables, buffs and the APL."""
    names=names or {};items=names.get('items',{});enchants=names.get('enchants',{});consumables=names.get('consumables',{})
    changes=[]
    for field in ('talents','race','professions','party'):
        if before.get(field)!=after.get(field):changes.append({'where':field,'before':before.get(field),'after':after.get(field)})
    for slot,(old,new) in enumerate(zip(before['equipment'],after['equipment'])):
        if old.get('id')!=new.get('id') or old.get('randomSuffix')!=new.get('randomSuffix'):
            changes.append({'where':f'gear/{SLOTS[slot]}',
                'before':{'id':old.get('id',0),'name':items.get(old.get('id'),'empty')},
                'after':{'id':new.get('id',0),'name':items.get(new.get('id'),'empty')}})
        if old.get('enchant')!=new.get('enchant'):
            changes.append({'where':f'enchant/{SLOTS[slot]}',
                'before':enchants.get(old.get('enchant'),old.get('enchant')),'after':enchants.get(new.get('enchant'),new.get('enchant'))})
    old_swap,new_swap=before.get('itemSwap') or [{}]*len(SLOTS),after.get('itemSwap') or [{}]*len(SLOTS)
    for slot,(old,new) in enumerate(zip(old_swap,new_swap)):
        if old!=new:
            changes.append({'where':f'swap/{SLOTS[slot]}',
                'before':{'id':old.get('id',0),'name':items.get(old.get('id'),'empty'),'enchant':enchants.get(old.get('enchant'),old.get('enchant'))},
                'after':{'id':new.get('id',0),'name':items.get(new.get('id'),'empty'),'enchant':enchants.get(new.get('enchant'),new.get('enchant'))}})
    for key in sorted(before['consumables'].keys()|after['consumables'].keys()):
        old,new=before['consumables'].get(key),after['consumables'].get(key)
        if old!=new:
            label=lambda value:[consumables.get(v,v) for v in value] if isinstance(value,list) else consumables.get(value,value)
            changes.append({'where':f'consumables/{key}','before':label(old),'after':label(new)})
    _walk(before['buffs'],after['buffs'],'buffs',changes)
    _walk(before['options'],after['options'],'options',changes)
    old_waits,new_waits=({stable(w['spell']):w for w in side.get('waits') or []} for side in (before,after))
    for key in sorted(old_waits.keys()|new_waits.keys()):
        if old_waits.get(key)!=new_waits.get(key):
            changes.append({'where':f'waits/{key}','before':old_waits.get(key),'after':new_waits.get(key)})
    _walk(before['rotation'],after['rotation'],'APL',changes)
    return changes


def summarize(changes,limit=4):
    def render(value):
        if value is None:return '∅'
        if isinstance(value,dict) and 'name' in value:return value['name']
        if isinstance(value,dict) and 'id' in value:return str(value['id'])
        text=value if isinstance(value,str) else stable(value)
        return text if len(text)<=90 else text[:87]+'…'
    parts=[f"{item['where']}: {render(item['before'])} → {render(item['after'])}" for item in changes[:limit]]
    if len(changes)>limit:parts.append(f'+{len(changes)-limit} more')
    return '; '.join(parts) if parts else 'No changes'


def brief(changes,limit=6):
    """Short labels for a candidate's changes: talents, race, gear and enchants by slot, consumables and buffs by
    name, and the APL as a count of edits, so a build's direction reads at a glance."""
    def render(value):
        if value is None:return 'none'
        if isinstance(value,dict) and 'name' in value:return value['name']
        if isinstance(value,list):return ', '.join(render(v) for v in value) or 'none'
        text=value if isinstance(value,str) else stable(value)
        return text if len(text)<=40 else text[:37]+'…'
    parts,apl=[],0
    for item in changes:
        where=item['where']
        if where.startswith('APL'):apl+=1;continue
        area,_,rest=where.partition('/')
        if area in ('gear','enchant'):label=rest+(' enchant' if area=='enchant' else '')
        elif area in ('buffs','options'):label=where.rsplit('/',1)[-1].split('[')[0]
        elif area=='consumables':label=rest
        else:label=where
        parts.append(f'{label}: {render(item["before"])} → {render(item["after"])}')
    if apl:parts.insert(0,f'APL: {apl} edit{"s" if apl>1 else ""}')
    if len(parts)>limit:parts=parts[:limit]+[f'+{len(parts)-limit} more']
    return parts
