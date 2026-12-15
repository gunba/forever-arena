#!/usr/bin/env python3
"""The best gear for a build on a run's fight bank, searched by moves: every legal item alone in every slot, then every
item set as combinations of its pieces (arena/gear_moves.py), repeated from the improved build until a pass applies
nothing (at most four passes). Rotation, talents, consumables and the swap set stay as they are.

Single swaps are screened on 400 paired fights, the near ones rescored on 3,000 and the best three a slot confirmed
on 10,000 fresh fights; set combinations on 1,000, 4,000 (the best three a set) and 10,000.

    tools/gear-search.py PROFILE RUN [--single-target] [--start REQUEST] [--refit] [--passes N] [--require-set SETS:PIECES] [--deny IDS] [--out FILE]
      RUN is a run directory or its name under ~/.cache/forever-arena/runs, whose calibrated bank and engine are used,
      or a single-target bank file such as profiles/banks/single.json, run on build/arena-sim. --single-target keeps
      the bank's fight lengths with one target a fight and removes the swap set. --start begins from another request
      (default: the profile's), which must already be legal. --refit first takes off every item the profile's rules
      refuse, leaving its enchant for the item that replaces it, and drops the rotation's uses of those items; the
      rest of the request must already be legal. --passes caps the passes (default 4). --require-set keeps a set bonus on every build: PIECES worn items of
      one of the comma-separated item set ids, such as 281,537:4 for the Horde warrior honor sets' shorter Intercept
      cooldown; it may be repeated. --deny refuses the comma-separated item ids in this search on top of the profile's
      rules (what a build loses without them; with --refit they come off the start). THREADS (4) and WORKERS (5) come
      from the environment.

Writes the best request to --out (default ~/.cache/forever-arena/gear-search/PROFILE[_single].request.json) and the
moves applied beside it (the same name ending .moves.json)."""
import argparse, copy, json, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'arena'))
import bank as B
import gear_moves as G
import profiles as PR

OUT = Path.home() / '.cache/forever-arena/gear-search'


def search(scorer, start, policy, catalog, passes=4, refused_uses=()):
    """The build after passes of single and set moves from start, and the moves applied in each pass. Items whose use
    the build may not press (refused_uses) are still worn for what else they give."""
    on_use = G.on_use_items() - set(refused_uses)
    build, history = start, []
    for number in range(1, passes + 1):
        applied = []
        for kind, moves, steps in (
                ('slots', G.slot_moves(catalog, build), [(400, 8484000001, G.near_best(3, 6)), (3000, 8585000001, G.best_per_group(3)),
                                                          (10000, 8686000001, G.best_per_group(3))]),
                ('sets', G.set_moves(catalog, build), [(1000, 8888000001, G.near_best(5, 6)), (4000, 8585000001, G.best_per_group(3)),
                                                        (10000, 8686000001, G.gaining)])):
            print(f'pass {number} {kind}: {len(moves)} moves', flush=True)
            confirmed = G.screen(scorer, build, moves, policy, on_use, steps)
            build, done = G.apply_best(scorer, build, confirmed, policy, on_use, 10000, 8686000001)
            for d in done:
                print(f'  applied {d["move"]} -> {d["combined"]:.1f}', flush=True)
            applied += done
        history.append(applied)
        if not applied:
            break
    return build, history


def without_refused(request, catalog):
    """The request without the items its catalog does not offer in their slots, each slot keeping only its enchant,
    and without the rotation's uses of those items; and the (slot, item id) pairs taken off."""
    request = copy.deepcopy(request)
    legal = {name: {item['id'] for item in items} for name, items in catalog['slots'].items()}
    items, removed = G.equipment(request), []
    for slot, item in enumerate(items):
        if item.get('id') and item['id'] not in legal.get(G.SLOTS.get(slot), ()):
            removed.append((slot, item['id']))
            items[slot] = {'enchant': item['enchant']} if item.get('enchant') else {}
    ids = {i for _, i in removed}
    rotation = G.player(request)['rotation']
    for key in ('prepullActions', 'priorityList'):
        if key in rotation:
            rotation[key] = [a for a in rotation[key] if not (a.get('action') or {}).get('castSpell', {}).get('spellId', {}).get('itemId') in ids]
    return request, removed


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('profile')
    parser.add_argument('run')
    parser.add_argument('--single-target', action='store_true')
    parser.add_argument('--start')
    parser.add_argument('--require-set', action='append', default=[])
    parser.add_argument('--refit', action='store_true')
    parser.add_argument('--passes', type=int, default=4)
    parser.add_argument('--deny', default='')
    parser.add_argument('--out')
    args = parser.parse_args()
    if args.run.endswith('.json'):
        bank = B.load_spec(args.run)
        if set(bank['targets']) != {'1'}:
            raise SystemExit('a bank file is uncalibrated, so only a single-target one can score builds; give a run instead')
    else:
        run = Path(args.run) if '/' in args.run else Path.home() / '.cache/forever-arena/runs' / args.run
        bank = json.loads((run / 'rules.json').read_text())['bank']
        G.ENGINE = run / 'engine/arena-sim'
    profile = PR.load(args.profile)
    if args.require_set:
        sets = [{'sets': [int(i) for i in ids.split(',')], 'pieces': int(pieces)}
                for ids, pieces in (each.split(':') for each in args.require_set)]
        profile = {**profile, 'require_sets': (profile.get('require_sets') or []) + sets}
    if args.deny:
        refused = {i.strip(): 'refused for this search (--deny)' for i in args.deny.split(',') if i.strip()}
        profile = {**profile, 'deny_items': {**(profile.get('deny_items') or {}), **refused}}
    policy = PR.policy_for(profile)
    start = json.loads(Path(args.start).read_text()) if args.start else profile['request']
    if args.single_target:
        bank = {**bank, 'targets': {'1': 1.0}}
        start = G.one_set(start)
    out = Path(args.out) if args.out else OUT / f'{args.profile}{"_single" if args.single_target else ""}.request.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    stem = out.name.removesuffix('.json').removesuffix('.request')
    G.ENGINE = Path(shutil.copy2(G.ENGINE, out.parent / f'{stem}.arena-sim'))
    scorer = G.Scorer(bank, areas=start['encounter'].get('areaTypes') or [])
    catalog = PR.catalog_for(start, policy)
    if args.refit:
        start, removed = without_refused(start, catalog)
        print('taken off:', ', '.join(f'{G.SLOT_NAMES[s]} {i}' for s, i in removed) or 'nothing', flush=True)
        if problems := PR.legality(start, policy):
            raise SystemExit(f'still not legal: {problems}')
    before = scorer.score(start, 10000, 8787000001)[0]
    refused = [i for rule in (profile.get('identity') or {}).get('forbidden_actions', []) for i in rule.get('item_ids', [])]
    build, history = search(scorer, start, policy, catalog, passes=args.passes, refused_uses=refused)
    after = scorer.score(build, 10000, 8787000001)[0]
    out.write_text(json.dumps(build))
    (out.parent / f'{stem}.moves.json').write_text(json.dumps({'before': round(before, 2), 'after': round(after, 2), 'passes': history}, indent=1))
    print(f'fresh fights: {before:.1f} -> {after:.1f}', flush=True)


if __name__ == '__main__':
    main()
