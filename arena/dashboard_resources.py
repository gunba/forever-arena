"""Read-only Linux/cgroup and NVIDIA telemetry for the dashboard, independent of the processes it observes."""
from collections import deque, OrderedDict
import csv
import io
import json
import math
import os
from pathlib import Path
import subprocess
import threading
import time

from run_record import observed_status
from resource_history import append_sample, read_samples, chart_history, FILENAME

CGROUP = Path('/sys/fs/cgroup')


def key_values(path):
    return {key: int(value) for key, value in (line.split() for line in path.read_text().splitlines())}


def limit_value(path):
    value = path.read_text().strip()
    return None if value == 'max' else int(value)


def pressure(path):
    try:
        line = next(line for line in path.read_text().splitlines() if line.startswith('some '))
        return float(dict(field.split('=') for field in line.split()[1:])['avg10'])
    except (OSError, ValueError, KeyError, StopIteration):
        return None


def number(value):
    try:
        result = float(value.strip())
        return result if math.isfinite(result) else None
    except ValueError:
        return None


def cpu_temperature():
    """Return the hottest readable CPU sensor in Celsius, or None."""
    values = []
    for name in Path('/sys/class/hwmon').glob('hwmon*/name'):
        try:
            if name.read_text().strip() not in ('coretemp', 'k10temp', 'zenpower'):
                continue
            for sensor in name.parent.glob('temp*_input'):
                try:
                    value = float(sensor.read_text()) / 1000
                    if 0 <= value <= 150:
                        values.append(value)
                except (OSError, ValueError):
                    continue
        except OSError:
            continue
    return max(values, default=None)


def nvidia_query(fields, kind='gpu'):
    result = subprocess.run(['nvidia-smi', f'--query-{kind}={fields}', '--format=csv,noheader,nounits'],
                            capture_output=True, text=True, timeout=2, check=True)
    return list(csv.reader(io.StringIO(result.stdout), skipinitialspace=True))


class ResourceSampler:
    """Sample every three seconds; snapshots never wait for a driver subprocess.

    The sampler thread owns counters/history. A lock publishes immutable snapshots
    to HTTP threads. Missing counters are null, never fabricated zero utilization.
    Live samples are appended to each attributed run's resources.jsonl. Bounded
    chart tails survive process completion and dashboard restarts; historical
    readings are explicitly distinguished from current machine readings.
    """
    interval = 3
    history_size = 1200

    def __init__(self, runs):
        self.runs = runs
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name='hardware-sampler', daemon=True)
        self.latest = {'sampled_at': None, 'host': {}, 'gpus': [], 'runs': {}, 'errors': []}
        self.host_history = deque(maxlen=self.history_size)
        self.run_history = {}
        self.previous_host = None
        self.previous_groups = {}
        self.started = time.monotonic()
        self.history_lock = threading.Lock()
        self.archive_cache = OrderedDict()

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=6)

    def _history(self, selected):
        folder = self.runs().get(selected)
        if folder is None:
            return [],None,[]
        try:
            stat = (folder/FILENAME).stat()
            key = (str(folder),stat.st_ino,stat.st_size,stat.st_mtime_ns)
            with self.history_lock:
                if key not in self.archive_cache:
                    self.archive_cache[key] = read_samples(folder,self.history_size)
                self.archive_cache.move_to_end(key)
                while len(self.archive_cache)>4:
                    self.archive_cache.popitem(last=False)
                return self.archive_cache[key]
        except FileNotFoundError:
            return [],None,[]
        except (OSError,ValueError) as error:
            return [],None,[f'Resource history unavailable: {error}']

    def snapshot(self, selected):
        with self.lock:
            current = self.latest
            run = current['runs'].get(selected)
            result = {key: value for key, value in current.items() if key not in ('runs', 'live_runs')} | {
                'run_live': selected in current.get('live_runs', ()),
                'age_seconds': None if current['sampled_at'] is None else max(0, time.time()-current['sampled_at']),
                'interval_seconds': self.interval, 'run': run,
                'host_history': list(self.host_history),
                'run_history': list(self.run_history.get(selected, ())) if run else [],
                'history_only':False,'history_mode':'host','history_samples':0,
            }
        rows,origin,errors = self._history(selected)
        result['errors'] = list(result['errors'])+errors
        if rows:
            result.update(chart_history(rows,origin,self.interval))
            if not result['run_live']:
                last = rows[-1]
                result.update({key:last[key] for key in ('host','gpus','run','sampled_at')})
                result.update(history_only=True,age_seconds=max(0,time.time()-last['sampled_at']),
                              errors=list(last.get('errors',[]))+errors)
        return result

    def _host(self):
        fields = Path('/proc/stat').read_text().splitlines()[0].split()[1:9]
        ticks = list(map(int, fields))
        total, idle = sum(ticks), ticks[3]+ticks[4]
        busy = None
        if self.previous_host:
            old_total, old_idle = self.previous_host
            if total > old_total:
                busy = 100*max(0, (total-old_total)-(idle-old_idle))/(total-old_total)
        self.previous_host = total, idle
        memory = {line.split(':')[0]: int(line.split()[1])*1024
                  for line in Path('/proc/meminfo').read_text().splitlines()}
        return {'cpu_percent': busy, 'logical_cpus': os.cpu_count(), 'cpu_temperature_c': cpu_temperature(),
                'memory_total_bytes': memory['MemTotal'], 'memory_available_bytes': memory['MemAvailable'],
                'memory_used_bytes': memory['MemTotal']-memory['MemAvailable'],
                'swap_total_bytes': memory['SwapTotal'], 'swap_used_bytes': memory['SwapTotal']-memory['SwapFree'],
                'cpu_pressure_percent': pressure(Path('/proc/pressure/cpu')),
                'memory_pressure_percent': pressure(Path('/proc/pressure/memory'))}

    def _group(self, saved, now):
        pid = saved['pid']
        entry = next(line for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines() if line.startswith('0::'))
        group = (CGROUP/entry.split('::', 1)[1].lstrip('/')).resolve()
        if not group.is_relative_to(CGROUP) or not group.name.endswith(('.service', '.scope')):
            raise ValueError('No attributable service cgroup; run usage unavailable')
        stats = key_values(group/'cpu.stat')
        identity = (str(group), group.stat().st_ino)
        previous = self.previous_groups.get(identity)
        cpu_cores = throttled = None
        if previous and now > previous[0]:
            elapsed, old = now-previous[0], previous[1]
            cpu_cores = max(0, stats['usage_usec']-old['usage_usec'])/1e6/elapsed
            periods = stats.get('nr_periods', 0)-old.get('nr_periods', 0)
            throttled = 100*(stats.get('nr_throttled', 0)-old.get('nr_throttled', 0))/periods if periods > 0 else 0.
        self.previous_groups[identity] = now, stats
        capacity = float(len(os.sched_getaffinity(pid)))
        memory_limits = []
        for parent in (group, *group.parents):
            if not parent.is_relative_to(CGROUP):
                break
            if (parent/'cpu.max').exists():
                quota, period = (parent/'cpu.max').read_text().split()
                if quota != 'max':
                    capacity = min(capacity, int(quota)/int(period))
            if (parent/'memory.max').exists():
                limit = limit_value(parent/'memory.max')
                if limit is not None:
                    memory_limits.append(limit)
        pids = set()
        for path in group.rglob('cgroup.procs'):
            try:
                pids.update(map(int, path.read_text().split()))
            except OSError:
                pass
        memory = key_values(group/'memory.stat')
        events = key_values(group/'memory.events')
        result = {'group': str(group.relative_to(CGROUP)), 'service': group.name,
                  'scope': 'Service totals, including child processes',
                  'cpu_cores': cpu_cores, 'cpu_capacity_cores': capacity,
                  'cpu_percent_of_limit': None if cpu_cores is None or not capacity else 100*cpu_cores/capacity,
                  'cpu_throttled_periods_percent': throttled,
                  'cpu_pressure_percent': pressure(group/'cpu.pressure'),
                  'memory_bytes': int((group/'memory.current').read_text()),
                  'memory_limit_bytes': min(memory_limits) if memory_limits else None,
                  'memory_peak_bytes': int((group/'memory.peak').read_text()),
                  'memory_anon_bytes': memory.get('anon'), 'memory_file_bytes': memory.get('file'),
                  'memory_pressure_percent': pressure(group/'memory.pressure'),
                  'swap_bytes': int((group/'memory.swap.current').read_text()),
                  'swap_limit_bytes': limit_value(group/'memory.swap.max'),
                  'oom_kills': events.get('oom_kill'), 'memory_limit_events': events.get('max'),
                  'process_count': len(pids)}
        return result, pids

    def _sample(self):
        now = time.monotonic()
        errors, gpus, processes = [], [], None
        host = self._host()
        try:
            for row in nvidia_query('index,uuid,name,utilization.gpu,utilization.memory,memory.used,memory.total,power.draw,power.limit,temperature.gpu'):
                index, uuid, name, busy, bandwidth, used, total, power, limit, temp = row
                gpus.append({'index': int(index), 'uuid': uuid, 'name': name, 'utilization_percent': number(busy),
                             'memory_activity_percent': number(bandwidth),
                             'memory_used_bytes': None if number(used) is None else number(used)*1024**2,
                             'memory_total_bytes': None if number(total) is None else number(total)*1024**2,
                             'power_watts': number(power), 'power_limit_watts': number(limit), 'temperature_c': number(temp)})
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            errors.append(f'NVIDIA device telemetry unavailable: {type(error).__name__}')
        if gpus:
            try:
                processes = [(uuid, int(pid), number(memory)) for uuid, pid, memory in
                             nvidia_query('gpu_uuid,pid,used_gpu_memory', 'compute-apps')]
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                errors.append(f'NVIDIA process VRAM unavailable: {type(error).__name__}')
        runs, groups, identities, live_runs = {}, {}, {}, []
        folders = self.runs()
        for name, folder in folders.items():
            try:
                status = observed_status(json.loads((folder/'status.json').read_text()))
                if not status or status.get('liveness') != 'alive':
                    continue
                live_runs.append(name)
                saved = status['process']
                identity = (saved['pid'], saved['start_ticks'], saved['boot_id'])
                group_path = Path(f"/proc/{saved['pid']}/cgroup").read_text()
                if group_path not in groups:
                    groups[group_path] = self._group(saved, now)
                group, pids = groups[group_path]
                if observed_status(status).get('liveness') != 'alive':
                    live_runs.remove(name)
                    continue
                if Path(f"/proc/{saved['pid']}/cgroup").read_text() != group_path:
                    raise ValueError('Process moved cgroups during sampling')
                vram = {}
                for gpu in gpus:
                    matches = [] if processes is None else [memory for uuid, pid, memory in processes if uuid == gpu['uuid'] and pid in pids]
                    vram[gpu['uuid']] = (None if processes is None or any(value is None for value in matches)
                                        else sum(matches)*1024**2)
                runs[name] = {**group, 'pid': saved['pid'], 'gpu_memory_bytes': vram}
                identities[name] = identity
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, StopIteration) as error:
                errors.append(f'{name}: resource attribution unavailable ({type(error).__name__})')
        elapsed = now-self.started
        host_point = {'elapsed_seconds': elapsed, 'cpu_percent': host['cpu_percent'],
                      'logical_cpus': host['logical_cpus'],
                      'cpu_temperature_c': host['cpu_temperature_c'],
                      'memory_gib': host['memory_used_bytes']/1024**3,
                      'memory_available_gib': host['memory_available_bytes']/1024**3,
                      'swap_gib': host['swap_used_bytes']/1024**3,
                      'gpus': {gpu['uuid']: {'utilization_percent': gpu['utilization_percent'],
                                            'memory_activity_percent': gpu['memory_activity_percent'],
                                            'temperature_c': gpu['temperature_c'],
                                            'power_watts': gpu['power_watts'],
                                            'memory_gib': None if gpu['memory_used_bytes'] is None else gpu['memory_used_bytes']/1024**3} for gpu in gpus}}
        points = {}
        sampled_at = time.time()
        for name, run in runs.items():
            points[name] = {
                    'elapsed_seconds': elapsed, 'cpu_percent': run['cpu_percent_of_limit'],
                    'cpu_cores': run['cpu_cores'],
                    'cpu_pressure_percent': run['cpu_pressure_percent'],
                    'memory_pressure_percent': run['memory_pressure_percent'],
                    'cpu_throttled_periods_percent': run['cpu_throttled_periods_percent'],
                    'swap_gib': run['swap_bytes']/1024**3,
                    'memory_anon_gib': None if run['memory_anon_bytes'] is None else run['memory_anon_bytes']/1024**3,
                    'memory_file_gib': None if run['memory_file_bytes'] is None else run['memory_file_bytes']/1024**3,
                    'memory_gib': run['memory_bytes']/1024**3,
                    'gpu_memory_gib': {key: None if value is None else value/1024**3 for key, value in run['gpu_memory_bytes'].items()}}
            try:
                append_sample(folders[name],{'format':1,'sampled_at':sampled_at,
                    'identity':(*identities[name],run['group']), 'host':host,'gpus':gpus,'run':run,
                    'host_point':host_point,'run_point':points[name],'errors':list(errors)})
            except (OSError,ValueError) as error:
                errors.append(f'{name}: resource history write failed ({error})')
        with self.lock:
            self.host_history.append(host_point)
            for name in list(self.run_history):
                if name not in runs or getattr(self, 'identities', {}).get(name) != identities[name]:
                    del self.run_history[name]
            for name, point in points.items():
                self.run_history.setdefault(name, deque(maxlen=self.history_size)).append(point)
            self.identities = identities
            self.latest = {'sampled_at': sampled_at, 'host': host, 'gpus': gpus, 'runs': runs,
                           'live_runs': live_runs, 'errors': errors}
        live_paths = {run['group'] for run in runs.values()}
        self.previous_groups = {key: value for key, value in self.previous_groups.items()
                                if str(Path(key[0]).relative_to(CGROUP)) in live_paths}

    def _loop(self):
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                self._sample()
            except Exception as error:
                with self.lock:
                    self.latest = {**self.latest, 'errors': [f'Hardware sample failed: {type(error).__name__}: {error}']}
            self.stop.wait(max(.1, self.interval-(time.monotonic()-started)))
