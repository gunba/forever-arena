"""Single-writer run records for the local experiment dashboard."""
import hashlib
import json
import os
from pathlib import Path
import socket
import time
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def atomic_json(path, data, indent=2):
    """Replace a JSON document atomically; reject non-finite numeric values."""
    path = Path(path)
    temporary = path.with_name(path.name + '.partial')
    try:
        temporary.write_text(json.dumps(data, indent=indent, allow_nan=False) + '\n')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def process_identity(pid=None):
    """Return Linux process identity; a PID alone can be reused after a crash."""
    pid = os.getpid() if pid is None else pid
    result = {'pid': pid, 'host': socket.gethostname()}
    try:
        result['boot_id'] = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        fields = Path(f'/proc/{pid}/stat').read_text().rpartition(')')[2].split()
        result['start_ticks'] = int(fields[19])
        result['process_state'] = fields[0]
    except (OSError, ValueError, IndexError):
        result['start_ticks'] = None
    return result


def observed_status(status):
    """Annotate a local nonterminal status when its recorded process no longer exists."""
    if not isinstance(status, dict) or status.get('state') not in ('Running', 'Evaluating'):
        return status
    saved = status.get('process')
    if (not isinstance(saved, dict) or saved.get('host') != socket.gethostname()
            or saved.get('start_ticks') is None or not isinstance(saved.get('pid'), int)
            or isinstance(saved.get('pid'), bool) or saved['pid'] <= 0):
        return {**status, 'liveness': 'unverified'}
    live = process_identity(saved['pid'])
    alive = (live.get('boot_id') == saved.get('boot_id') and live.get('start_ticks') == saved['start_ticks']
             and live.get('process_state') not in ('Z', 'X'))
    return {**status, 'state': status['state'] if alive else 'Interrupted', 'liveness': 'alive' if alive else 'exited'}


class RunRecord:
    """Append events and atomically publish status from one orchestration thread."""
    def __init__(self, directory, started=None, observer=None):
        self.directory = Path(directory)
        self.started = time.monotonic() if started is None else started
        self.process = process_identity()
        self.observer = observer
        self.phase = 'Starting'

    def event(self, kind, **fields):
        row = {**fields, 'kind': kind, 'elapsed_seconds': round(time.monotonic() - self.started, 4),
               'recorded_at': utc_now()}
        encoded = json.dumps(row, allow_nan=False)
        with (self.directory / 'metrics.jsonl').open('a') as stream:
            stream.write(encoded + '\n')
        if self.observer is None:
            print(encoded, flush=True)
        else:
            self.observer(dict(row))
        return row

    def status(self, state, phase=None, **fields):
        if phase is not None:
            self.phase = phase
        atomic_json(self.directory / 'status.json', {
            'state': state, 'phase': self.phase, 'updated_at': utc_now(),
            'process': self.process, **fields})
