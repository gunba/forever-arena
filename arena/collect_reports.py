#!/usr/bin/env python3
"""Preserve agent modeling reports from simulator-run event logs."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNS = Path.home() / '.cache/forever-arena/runs'
DEFAULT_INDEX = Path.home() / '.cache/forever-arena/report-index.json'
DEFAULT_OUTPUT = ROOT / 'docs/apl-search-reports.jsonl'


def identity(run, agent, message):
    raw = json.dumps([run, agent, message], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def collect(runs, output, index):
    output.parent.mkdir(parents=True, exist_ok=True)
    index.parent.mkdir(parents=True, exist_ok=True)
    lock_path = index.with_suffix('.lock')
    with lock_path.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            offsets = json.loads(index.read_text()) if index.exists() else {}
        except (OSError, ValueError):
            offsets = {}
        known = set()
        count = 0
        if output.exists():
            for line in output.read_text().splitlines():
                row = json.loads(line)
                known.add(identity(row['run'], row['agent'], row['message']))
                count += 1
        added = []
        for path in sorted(runs.glob('*/metrics.jsonl')):
            stat = path.stat()
            previous = offsets.get(str(path), {})
            offset = previous.get('offset', 0) if previous.get('inode') == stat.st_ino else 0
            if not isinstance(offset, int) or offset < 0 or offset > stat.st_size:
                offset = 0
            with path.open('rb') as stream:
                stream.seek(offset)
                while True:
                    start = stream.tell()
                    line = stream.readline()
                    if not line or not line.endswith(b'\n'):
                        stream.seek(start)
                        break
                    try:
                        row = json.loads(line)
                    except (UnicodeError, ValueError):
                        continue
                    if row.get('kind') != 'agent_report' or not isinstance(row.get('message'), str):
                        continue
                    run = Path(row.get('run') or path.parent.name).name
                    if run == 'feral-apl-report-check-01':
                        continue
                    agent = str(row.get('agent') or '')
                    message = row['message'].strip()
                    key = identity(run, agent, message)
                    if message and key not in known:
                        known.add(key)
                        added.append({'run': run, 'agent': agent, 'reported_at': row.get('recorded_at'),
                                      'message': message, 'source': str(path)})
                offsets[str(path)] = {'inode': stat.st_ino, 'offset': stream.tell()}
        if added:
            with output.open('a', encoding='utf-8') as stream:
                for row in added:
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
                stream.flush()
                os.fsync(stream.fileno())
            count += len(added)
        temporary = index.with_suffix('.tmp')
        temporary.write_text(json.dumps(offsets, sort_keys=True) + '\n')
        os.replace(temporary, index)
        return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, default=DEFAULT_RUNS)
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument('--index', type=Path, default=DEFAULT_INDEX)
    args = parser.parse_args()
    print(json.dumps({'saved_reports': collect(args.runs, args.output, args.index)}), flush=True)


if __name__ == '__main__':
    main()
