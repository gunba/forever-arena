#!/usr/bin/env python3
"""Refresh profiles/gear-policy.json's crafter_only list from Wowhead's Forever tooltips.

An item that binds when picked up and is only made by a profession can be worn only by a character with that
profession: nobody else can make it, and the crafter cannot trade it. Upstream's database records how an item
is made but not how it binds, so this reads the binding of every crafted item from Wowhead's Forever
tooltips and writes `crafter_only` (item id to profession) for the engine, leaving the policy's other
settings alone.

    tools/crafter-policy.py [--threads 8]
"""
import argparse
import concurrent.futures
import json
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / 'profiles' / 'gear-policy.json'
DATABASE = ROOT / 'upstream' / 'assets' / 'database' / 'db.json'
TOOLTIP = 'https://nether.wowhead.com/forever/tooltip/item/{}'


def binding(item):
    """Return how the item binds on Wowhead's Forever tooltip, or None when it cannot be read."""
    for attempt in range(4):
        out = subprocess.run(['curl', '-s', '-m', '20', '-A', 'Mozilla/5.0', TOOLTIP.format(item)],
                             capture_output=True, text=True).stdout
        try:
            data = json.loads(out)
        except ValueError:
            time.sleep(2 + 3 * attempt)
            continue
        tooltip = data.get('tooltip', '')
        return 'pickup' if 'Binds when picked up' in tooltip else 'other'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args()
    crafted = {}
    for item in json.loads(DATABASE.read_text())['items']:
        sources = item.get('sources', [])
        professions = {source['crafted'].get('profession') for source in sources if 'crafted' in source}
        # Only an item every source of which is one profession's recipe is tied to that profession.
        if sources and len(professions) == 1 and all('crafted' in source for source in sources):
            crafted[item['id']] = professions.pop()
    with concurrent.futures.ThreadPoolExecutor(args.threads) as pool:
        bindings = dict(zip(crafted, pool.map(binding, crafted)))
    unread = sorted(item for item, bind in bindings.items() if bind is None)
    if unread:
        raise SystemExit(f'could not read {len(unread)} tooltips, such as {unread[:5]}; nothing written')
    policy = json.loads(POLICY.read_text())
    policy['crafter_only'] = {str(item): crafted[item] for item in sorted(crafted) if bindings[item] == 'pickup'}
    POLICY.write_text(json.dumps(policy, indent=1) + '\n')
    print(f'{len(policy["crafter_only"])} of {len(crafted)} crafted items bind to their crafter')


if __name__ == '__main__':
    main()
