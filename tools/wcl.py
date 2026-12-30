"""A small Warcraft Logs client for comparing real fights with the simulator; import it from a script.

    q(query, **variables)                      runs a GraphQL query and returns its data
    events(report, fight, type, source, start, end, extra)
                                               every event of a type (DamageDone, Casts, Buffs, CombatantInfo, ...) in
                                               the report's milliseconds; extra adds arguments, such as ',targetID:5'

The API answers at www.warcraftlogs.com for Forever reports too (forever.warcraftlogs.com refuses API calls). The
client's id and secret come from the file WCL_ENV names, as WCL_CLIENT_ID=... and WCL_CLIENT_SECRET=... lines.

A buff missing from a player's auras was not always missing: the log leaves out raid buffs applied before it began or
between pulls. Casts events with ',includeResources:true' carry the caster's real attackPower and maxHitPoints, which
settle it."""
import base64, json, os, time, urllib.error, urllib.request
from pathlib import Path

ENV = Path(os.environ.get('WCL_ENV', Path.home() / 'Desktop/Projects/wcl-mcp/.env'))
SITE = 'https://www.warcraftlogs.com'
AGENT = {'User-Agent': 'Mozilla/5.0 wcl-client'}
_token = None


def token():
    global _token
    if not _token:
        env = dict(line.split('=', 1) for line in ENV.read_text().splitlines() if '=' in line)
        login = f"{env['WCL_CLIENT_ID'].strip()}:{env['WCL_CLIENT_SECRET'].strip()}"
        request = urllib.request.Request(f'{SITE}/oauth/token', b'grant_type=client_credentials',
                                         {**AGENT, 'Authorization': 'Basic ' + base64.b64encode(login.encode()).decode()})
        _token = json.load(urllib.request.urlopen(request))['access_token']
    return _token


def q(query, **variables):
    body = json.dumps({'query': query, 'variables': variables}).encode()
    headers = {**AGENT, 'Authorization': 'Bearer ' + token(), 'Content-Type': 'application/json'}
    for attempt in range(4):
        try:
            answer = json.load(urllib.request.urlopen(urllib.request.Request(f'{SITE}/api/v2/client', body, headers)))
            break
        except urllib.error.HTTPError as error:
            if error.code != 429 or attempt == 3:
                raise
            time.sleep(10)
    if answer.get('errors'):
        raise SystemExit(json.dumps(answer['errors'])[:800])
    return answer['data']


def events(report, fight, kind, source=None, start=0, end=None, extra=''):
    out = []
    while start is not None:
        args = f'fightIDs:[{fight}],dataType:{kind},limit:10000,startTime:{start},endTime:{end}{extra}'
        if source:
            args += f',sourceID:{source}'
        page = q('query($c:String){reportData{report(code:$c){events(%s){data nextPageTimestamp}}}}' % args,
                 c=report)['reportData']['report']['events']
        out += page['data']
        start = page['nextPageTimestamp']
    return out
