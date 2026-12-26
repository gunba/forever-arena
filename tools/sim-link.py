#!/usr/bin/env python3
"""A short WoWSims link for a request or a profile's request: the engine exports the sim URL, TinyURL shortens it,
and the short link's redirect is checked against the long one. The site holds a link's build back until the reader
presses Import on its "Import from link" prompt, with every box ticked; until then it runs its own default build, so say
so when handing a link over.

    tools/sim-link.py PROFILE | REQUEST.json:SPEC
      SPEC is the request's spec, such as SpecDpsWarrior, when a file is given."""
import http.client, json, subprocess, sys, tempfile, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATHS = {'SpecDpsWarrior': 'warrior/dps', 'SpecProtectionWarrior': 'warrior/protection', 'SpecFeralCatDruid': 'druid/feralcat',
         'SpecBalanceDruid': 'druid/balance', 'SpecHunter': 'hunter/dps', 'SpecMage': 'mage/dps', 'SpecRogue': 'rogue/dps',
         'SpecDpsPriest': 'priest/dps', 'SpecWarlock': 'warlock/dps', 'SpecRetributionPaladin': 'paladin/retribution',
         'SpecProtectionPaladin': 'paladin/protection'}


def short(url):
    link = urllib.request.urlopen('https://tinyurl.com/api-create.php?' + urllib.parse.urlencode({'url': url}), timeout=30).read().decode().strip()
    parts = urllib.parse.urlparse(link)
    connection = http.client.HTTPSConnection(parts.netloc, timeout=30)
    connection.request('HEAD', parts.path)
    if connection.getresponse().getheader('Location') != url:
        raise SystemExit(f'{link} does not redirect to the sim link')
    return link


def main():
    arg = sys.argv[1]
    if '.json:' in arg:
        path, spec = arg.rsplit(':', 1)
        request = json.loads(Path(path).read_text())
    else:
        profile = json.loads((ROOT / 'profiles' / f'{arg}.json').read_text())
        request, spec = profile['request'], profile['spec']
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'request.json'
        path.write_text(json.dumps(request))
        out = subprocess.run([str(ROOT / 'build/arena-sim'), 'export', '--request', str(path), '--json', str(Path(folder) / 'x.json'),
                              '--url', f'https://www.wowsims.com/forever/{PATHS[spec]}/'], capture_output=True, text=True)
    urls = [w for w in (out.stdout + out.stderr).split() if w.startswith('https://www.wowsims.com')]
    if not urls:
        raise SystemExit((out.stderr or out.stdout).strip()[:300])
    print(short(urls[-1]))


if __name__ == '__main__':
    main()
