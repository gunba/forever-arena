#!/usr/bin/env python3
"""Refresh profiles/gear-policy.json from ForeverGear's availability data.

ForeverGear (gunba/wow-addons, projects/ForeverGear) records, from Wowhead's Forever database, which items
have no known source and which open only with content that has a date or none yet. Enchants whose applying
item is not in the game's data are denied too. This writes the policy's
`deny`, `deny_enchants`, `alliance_only` and `horde_only` lists from it, for builds as of --at (by default
Forever's launch) and a PvP rank of at most --pvp-rank, and leaves the policy's other settings alone. Upstream's database has no source or
faction data for most of these items, so the engine cannot tell on its own.

    tools/forevergear-policy.py [--at 2026-11-04T23:00:00Z] [--pvp-rank 9] [--from DIR]
"""
import argparse
import csv
import datetime
import io
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / 'profiles' / 'gear-policy.json'
REPO, BASE = 'gunba/wow-addons', 'projects/ForeverGear'
FILES = {'unavailable': 'data/unavailable.tsv', 'index': 'data/index.tsv', 'availability': 'pipeline/availability.json',
         'enchants': 'addon/ForeverGear/Data/Enchants.lua'}

# Honor-rank titles in item names. Sergeant is both factions' rank 3 and is left out; Knight-Champion is
# matched before Champion.
# Lorekeeper Lydros in Dire Maul gives these arcana (Rapidity, Focus, Protection) for its librams;
# ForeverGear's pattern for Zul'Gurub enchants matches their names.
DUNGEON_ENCHANTS = {2543, 2544, 2545}
# New Forever items (ids from 200000) are often on Wowhead without a source yet, upstream's own presets
# use some of them, so only classic items are denied for lacking one.
NEW_ITEM_FLOOR = 200000

# Rewards of Cenarion Hold's Battlegear quests, bought with Field Duty badges. Field Duty opens with the gates of
# Ahn'Qiraj, which have no date, but the quests are in Silithus's category rather than the Ahn'Qiraj War
# category ForeverGear gates.
FIELD_DUTY = {'Gloves of Earthen Power', 'Band of Earthen Wrath', 'Earthweave Cloak', 'Grace of Earth',
              'Band of Earthen Might', 'Earthpower Vest', 'Deeprock Bracers', 'Earthcalm Orb', 'Rockfury Bracers',
              'Might of Cenarius', 'Earthstrike', 'Fist of Cenarius', 'Wrath of Cenarius'}

# The rank each title needs (Alliance, Horde). Rank-gated PvP gear is named for its rank: Forever's epic
# Premier pieces (Premier Legionnaire's at rank 8 up to Premier High Warlord's at 14) and classic rank gear.
RANKS = {'Private': 1, 'Scout': 1, 'Corporal': 2, 'Grunt': 2, 'Sergeant': 3, 'Master Sergeant': 4,
         'Senior Sergeant': 4, 'Sergeant Major': 5, 'First Sergeant': 5, 'Knight': 6, 'Stone Guard': 6,
         'Knight-Lieutenant': 7, 'Blood Guard': 7, 'Knight-Captain': 8, 'Legionnaire': 8, 'Knight-Champion': 9,
         'Centurion': 9, 'Lieutenant Commander': 10, 'Champion': 10, 'Commander': 11, 'Lieutenant General': 11,
         'Marshal': 12, 'General': 12, 'Field Marshal': 13, 'Warlord': 13, 'Grand Marshal': 14, 'High Warlord': 14}
TITLE = re.compile(r"^(?:Premier )?(" + '|'.join(sorted(RANKS, key=len, reverse=True)) + r")'s\b")
# The beta client's weekly cap on Rank Points first allows rank 9 in a season's sixth week, which begins
# on 8 or 9 December when the season opens at launch: the highest rank a character can hold when raids open.
PVP_RANK = 9

ALLIANCE = re.compile(r"\b(Private|Corporal|Master Sergeant|Sergeant Major|Knight|Knight-Lieutenant|Knight-Captain"
                      r"|Knight-Champion|Lieutenant Commander|Commander|Marshal|Field Marshal|Grand Marshal)'s\b")
HORDE = re.compile(r"(?<![\w-])(Scout|Grunt|Senior Sergeant|First Sergeant|Stone Guard|Blood Guard|Legionnaire"
                   r"|Centurion|Champion|Lieutenant General|General|Warlord|High Warlord)'s\b")


def fetch(source, name):
    if source:
        return (Path(source) / FILES[name]).read_text()
    return subprocess.run(['gh', 'api', f'repos/{REPO}/contents/{BASE}/{FILES[name]}', '-H',
                           'Accept: application/vnd.github.raw'], check=True, capture_output=True, text=True).stdout


def commit(source):
    if source:
        return subprocess.run(['git', '-C', source, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    return subprocess.run(['gh', 'api', f'repos/{REPO}/commits/main', '--jq', '.sha'],
                          check=True, capture_output=True, text=True).stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--at', help='date the builds are for (ISO 8601); default Forever launch')
    parser.add_argument('--pvp-rank', type=int, default=PVP_RANK, help=f'highest PvP rank reached (default {PVP_RANK})')
    parser.add_argument('--from', dest='source', help='a ForeverGear checkout instead of GitHub')
    args = parser.parse_args()

    availability = json.loads(fetch(args.source, 'availability'))
    gates = availability['gates']
    at = (datetime.datetime.fromisoformat(args.at.replace('Z', '+00:00')).timestamp() if args.at
          else gates['launch_pvp']['from'])
    open_gate = {name: gate['from'] is not None and gate['from'] <= at for name, gate in gates.items()}
    gate_of = {rule['why']: rule['gate'] for rule in availability['rules']}

    reasons = {}
    for row in csv.reader(io.StringIO(fetch(args.source, 'unavailable')), delimiter='\t'):
        if row and row[0].isdigit():
            reasons.setdefault(int(row[0]), []).append((row[1], row[2]))
    deny, alliance, horde = set(), set(), set()
    for item, rows in reasons.items():
        name = rows[0][0]
        for _, reason in rows:
            kind, _, detail = reason.partition(': ')
            if kind != 'gated':
                if 'placeholder' in reason or item < NEW_ITEM_FLOOR:
                    deny.add(item)
                continue
            whys = [why.strip() for why in detail.split(';')]
            # Some reasons are worded differently from the rule that set them ("sold by a PvP vendor").
            gates_ = [gate_of.get(why) or ('launch_pvp' if re.search('PvP|battleground', why) else '') for why in whys]
            if not all(open_gate.get(gate, False) for gate in gates_):
                deny.add(item)
        ranked = any('PvP rank' in reason for _, reason in rows)
        if (name.startswith('Premier ') or ranked) and (title := TITLE.match(name)) and RANKS[title[1]] > args.pvp_rank:
            deny.add(item)
        if ALLIANCE.search(name):
            alliance.add(item)
        elif HORDE.search(name):
            horde.add(item)

    for row in csv.reader(io.StringIO(fetch(args.source, 'index')), delimiter='\t'):
        if not (row and row[0].isdigit()):
            continue
        if row[1] in FIELD_DUTY and not open_gate['raids_unannounced']:
            deny.add(int(row[0]))
        if row[1].startswith('Premier ') and (title := TITLE.match(row[1])) and RANKS[title[1]] > args.pvp_rank:
            deny.add(int(row[0]))

    deny_enchants = set()
    for line in fetch(args.source, 'enchants').splitlines():
        effect = re.search(r'\be=(\d+)', line)
        gate = re.search(r'\bg="(\w+)"', line)
        if effect and int(effect.group(1)) not in DUNGEON_ENCHANTS and (
                re.search(r'\bna=1\b', line) or (gate and not open_gate.get(gate.group(1), False))):
            deny_enchants.add(int(effect.group(1)))

    policy = json.loads(POLICY.read_text())
    policy.update(deny=sorted(deny), deny_enchants=sorted(deny_enchants),
                  alliance_only=sorted(alliance - deny), horde_only=sorted(horde - deny),
                  forevergear={'commit': commit(args.source), 'pvp_rank': args.pvp_rank,
                               'at': datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat()})
    POLICY.write_text(json.dumps(policy, indent=1) + '\n')
    print(f'deny {len(deny)} items and {len(deny_enchants)} enchants; '
          f'{len(alliance - deny)} Alliance-only and {len(horde - deny)} Horde-only items')


if __name__ == '__main__':
    main()
