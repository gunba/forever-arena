"""Append-only hardware evidence for one run; bounded reads for the dashboard."""
import json
import math
from pathlib import Path

FILENAME = 'resources.jsonl'


def append_sample(folder, sample):
    """Append one complete sample. The dashboard sampler is the sole writer."""
    path = Path(folder)/FILENAME
    if path.is_symlink():
        raise ValueError('Resource history must not be a symlink')
    payload = json.dumps(sample,allow_nan=False,separators=(',',':')).encode()+b'\n'
    with path.open('a+b') as stream:
        if stream.seek(0,2):
            stream.seek(-1,2)
            if stream.read(1) != b'\n':
                # A crash may leave a partial record; do not join the next sample to it.
                stream.write(b'\n')
        stream.write(payload)


def decode(line):
    def reject(value):
        raise ValueError(f'Nonfinite resource number: {value}')
    row = json.loads(line,parse_constant=reject)
    if (not isinstance(row,dict) or row.get('format') != 1
            or not isinstance(row.get('sampled_at'),(float,int))
            or not math.isfinite(row['sampled_at']) or row['sampled_at'] <= 0
            or any(not isinstance(row.get(k),dict) for k in ('host','run','host_point','run_point'))
            or not isinstance(row.get('gpus'),list)):
        raise ValueError('Unsupported resource record')
    return row


def read_samples(folder, limit=1200, byte_limit=8*1024**2):
    """Read complete records from a bounded tail; return rows, time origin and errors.

    The origin is the first valid file record when available. Missing files are
    empty histories. A partial final line is ignored while a writer is active.
    """
    if limit < 1 or byte_limit < 1:
        raise ValueError('Resource history limits must be positive')
    path = Path(folder)/FILENAME
    if path.is_symlink():
        raise ValueError('Resource history must not be a symlink')
    try:
        with path.open('rb') as stream:
            first = stream.readline(128*1024)
            size = stream.seek(0,2)
            start = max(0,size-byte_limit)
            stream.seek(start)
            if start:
                stream.readline()
            lines = stream.read().splitlines(keepends=True)
    except FileNotFoundError:
        return [],None,[]
    rows,bad = [],0
    for line in lines[-limit:]:
        if not line.endswith(b'\n'):
            continue
        try:
            rows.append(decode(line))
        except (ValueError,TypeError):
            bad += 1
    try:
        origin = decode(first)['sampled_at']
    except (ValueError,TypeError):
        origin = rows[0]['sampled_at'] if rows else None
    return rows,origin,([f'{bad} unreadable resource records skipped'] if bad else [])


def chart_history(rows, origin, interval):
    """Rebase wall-clock samples and separate process restarts or sampling gaps."""
    host,run,gpus = [],[],{}
    segment = 0
    previous = None
    for row in rows:
        if previous and (row.get('identity') != previous.get('identity')
                         or row['sampled_at']-previous['sampled_at'] > interval*3
                         or row['sampled_at'] < previous['sampled_at']):
            segment += 1
        time_fields = {'elapsed_seconds':row['sampled_at']-origin,'segment':segment}
        host.append({**row['host_point'],**time_fields})
        run.append({**row['run_point'],**time_fields})
        for gpu in row['gpus']:
            gpus[gpu['uuid']] = gpu
        previous = row
    return {'host_history':host,'run_history':run,'history_gpus':list(gpus.values()),
            'history_from':rows[0]['sampled_at'],'history_to':rows[-1]['sampled_at'],
            'history_samples':len(rows),'history_mode':'run'}
