export function resourceCharts(data) {
  const run = data?.run, host = data?.host || {}, gpus = data?.history_gpus || data?.gpus || [];
  const hostRows = data?.host_history || [], runRows = data?.run_history || [];
  const charts = [];
  const segmented = new Set([...hostRows,...runRows].map(p=>p.segment)).size>1;
  const add = (title, unit, series, max, note) => charts.push({title, y_unit: unit, x: 'elapsed_seconds', y: 'value', group: 'series', y_max: max, caption: note,
    records: series.flatMap(([name, records, get]) => records.map(p => ({elapsed_seconds:p.elapsed_seconds,
      series:segmented?`${name} · ${p.segment+1}`:name, value:get(p)})))});
  const gpuName = g => gpus.length>1?`GPU ${g.index} ${g.uuid.slice(-4)}`:`GPU ${g.index}`;
  const finiteMax = values => values.some(Number.isFinite)?Math.max(...values.filter(Number.isFinite)):undefined;
  add('CPU · logical cores busy', 'cores', [
    ['Service', runRows, p => p.cpu_cores], ['Whole PC', hostRows, p => Number.isFinite(p.cpu_percent) ? p.cpu_percent * (p.logical_cpus ?? host.logical_cpus) / 100 : null]],
    host.logical_cpus, run ? `Service allowance ${run.cpu_capacity_cores} cores` : 'No verified live service for selected run');
  add('GPU · device utilization', '%', gpus.flatMap(g => [
    [gpuName(g), hostRows, p => p.gpus?.[g.uuid]?.utilization_percent],
    [`Memory activity ${gpuName(g)}`, hostRows, p => p.gpus?.[g.uuid]?.memory_activity_percent]]), 100, 'Whole device · all applications');
  add('RAM · service and whole PC', 'GiB', [
    ['Service', runRows, p => p.memory_gib], ['PC used', hostRows, p => p.memory_gib],
    ['PC available', hostRows, p => p.memory_available_gib]], host.memory_total_bytes / 1024**3,
    'Service includes file cache; overlaps PC used');
  add('VRAM · allocations', 'GiB', gpus.flatMap(g => [
    [`Service ${gpuName(g)}`, runRows, p => p.gpu_memory_gib?.[g.uuid]],
    [`Device ${gpuName(g)}`, hostRows, p => p.gpus?.[g.uuid]?.memory_gib]]),
    finiteMax(gpus.map(g => Number.isFinite(g.memory_total_bytes)?g.memory_total_bytes / 1024**3:null)), 'Service = compute-process allocation');
  add('Temperatures', '°C', [['CPU hottest sensor', hostRows, p => p.cpu_temperature_c],
    ...gpus.map(g => [gpuName(g), hostRows, p => p.gpus?.[g.uuid]?.temperature_c])], undefined,
    'Hardware sensors · unavailable readings omitted');
  add('GPU · power draw', 'W', gpus.map(g => [gpuName(g), hostRows, p => p.gpus?.[g.uuid]?.power_watts]),
    finiteMax(gpus.map(g => g.power_limit_watts)),
    gpus.map(g => `${g.name} · cap ${g.power_limit_watts ?? '—'} W`).join(' / '));
  add('Service RAM · anonymous / cache', 'GiB', [
    ['Anonymous', runRows, p => p.memory_anon_gib], ['File/cache', runRows, p => p.memory_file_gib]],
    undefined, 'Both are included in service RAM');
  add('Service pressure / CPU throttle', '%', [
    ['CPU stall',runRows,p=>p.cpu_pressure_percent], ['Memory stall',runRows,p=>p.memory_pressure_percent],
    ['Quota throttle',runRows,p=>p.cpu_throttled_periods_percent]], undefined, 'Stall: 10s average · throttle: quota periods');
  add('Swap · service / whole PC', 'GiB', [
    ['Service',runRows,p=>p.swap_gib], ['Whole PC',hostRows,p=>p.swap_gib]], undefined,
    'Allocated swap, not swap I/O rate');
  return charts;
}

export function renderResourceDetails(data, {el, fmt}) {
  const status = document.getElementById('hardware-status'), warnings = document.getElementById('hardware-warnings');
  const target = document.getElementById('hardware-details');
  const run = data?.run, host = data?.host || {};
  const gib = v => Number.isFinite(v) ? `${fmt(v/1024**3)} GiB` : 'unavailable';
  const percent = v => Number.isFinite(v) ? `${fmt(v,1)}%` : 'unavailable';
  const age = data?.age_seconds;
  const historical = data?.history_only;
  const stale = !historical && (!data?.sampled_at || age == null || age > 10);
  status.textContent = data?.sampled_at ? `${historical?'RECORDED':stale?'STALE':'LIVE'} hardware · ${new Date(data.sampled_at*1000).toLocaleString()}` : 'Waiting for hardware sample';
  status.classList.toggle('stale',stale);
  const details = [
    ['Scope',run ? `${historical?'Last recorded · ':''}${run.service}` : 'Selected run inactive · current PC readings, not past run usage'],
    ['History',data?.history_mode==='run'?`${data.history_samples} samples · ${new Date(data.history_from*1000).toLocaleTimeString()}–${new Date(data.history_to*1000).toLocaleTimeString()} · restarts/gaps split into segments`:'No recorded history for selected run'],
    ['RAM cap / peak', run ? `${gib(run.memory_limit_bytes)} / ${gib(run.memory_peak_bytes)}` : '—'],
    ['RAM anon / cache',run ? `${gib(run.memory_anon_bytes)} / ${gib(run.memory_file_bytes)}` : '—'],
    ['Swap service / PC',`${gib(run?.swap_bytes)} / ${gib(host.swap_used_bytes)}`],
    ['CPU throttle',percent(run?.cpu_throttled_periods_percent)],
    ['CPU / memory stall',`${percent(run?.cpu_pressure_percent)} / ${percent(run?.memory_pressure_percent)}`],
    ['OOM kills / memory cap hits',`${run?.oom_kills ?? '—'} / ${run?.memory_limit_events ?? '—'}`]
  ];
  target.replaceChildren(...details.map(([key,value])=>{const item=el('span',key+': ');item.append(el('strong',value));return item;}));
  const messages = [...(data?.errors || [])];
  if (!data?.run_live && data?.history_mode!=='run') messages.push('No hardware history was recorded for this run. Hardware charts show the current PC, not that run.');
  if (data?.sampled_at && stale) messages.unshift(`Hardware sample is ${fmt(age,0)}s old; displayed readings are stale.`);
  if (run?.oom_kills) messages.push(`${run.oom_kills} service OOM kills.`);
  if (run?.memory_limit_events) messages.push(`${run.memory_limit_events} memory-cap events.`);
  warnings.textContent=messages.join(' · ');warnings.hidden=!messages.length;
}
