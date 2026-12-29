// Trends: responsive performance analytics over /api/telemetry, Graphite-styled.
// Classic inline script: exposes const trends with mount(element)/hide().
// Pure helpers are DOM-free so tests/trends.test.js can require() this file.
const trends = (() => {
  const POLL_MS = 10000;
  const DEFAULT_SECONDS = 900;
  const LOW_HEADROOM_GB = 1;
  const CHART_NS = 'http://www.w3.org/2000/svg';
  const CHART_BOX = {width: 320, height: 132, padLeft: 34, padRight: 10, padTop: 10, padBottom: 20};
  const WINDOWS = [
    {seconds: 300, label: '5 min'},
    {seconds: 900, label: '15 min'},
    {seconds: 3600, label: '1 hour'},
    {seconds: 21600, label: '6 hours'},
    {seconds: 86400, label: '24 hours'},
    {seconds: 604800, label: '7 days'}
  ];
  const METRICS = [
    {key: 'gen_tps', title: 'Generation', unit: 'tok/s', digits: 1},
    {key: 'cache_pct', title: 'Cache hit', unit: '%', digits: 1},
    {key: 'queue', title: 'Queued', unit: 'req', digits: 0},
    {key: 'active', title: 'Active', unit: 'req', digits: 0},
    {key: 'headroom_gb', title: 'Memory headroom', unit: 'GB', digits: 2},
    {key: 'ttft_p95', title: 'First token p95', unit: 'ms', digits: 1}
  ];

  // ---- pure helpers (no DOM, no clock reads beyond explicit arguments) ----
  const num = (value, digits = 0) => Number.isFinite(value)
    ? value.toLocaleString('en-US', {maximumFractionDigits: digits})
    : '—';

  function clock(ts, withSeconds = true) {
    if (!Number.isFinite(ts)) return '—';
    const options = withSeconds
      ? {hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false}
      : {hour: '2-digit', minute: '2-digit', hour12: false};
    return new Date(ts * 1000).toLocaleTimeString('en-GB', options);
  }

  function windowLabel(seconds) {
    const known = WINDOWS.find(w => w.seconds === seconds);
    if (known) return known.label;
    if (Number.isFinite(seconds) && seconds >= 60) return Math.round(seconds / 60) + ' min';
    if (Number.isFinite(seconds)) return Math.round(seconds) + ' s';
    return '—';
  }

  function buildUrl(seconds, model) {
    let url = '/api/telemetry?seconds=' + encodeURIComponent(seconds);
    if (model) url += '&model=' + encodeURIComponent(model);
    return url;
  }

  const latestSample = samples => Array.isArray(samples) && samples.length ? samples[samples.length - 1] : null;

  function axisMax(value) {
    if (!Number.isFinite(value) || value <= 0) return 1;
    const step = Math.pow(10, Math.floor(Math.log10(value))) / 2;
    return Math.ceil(value / step) * step;
  }

  const usablePoint = (sample, key) => Boolean(sample) && typeof sample === 'object'
    && Number.isFinite(sample.ts) && Number.isFinite(sample[key]);

  function chartData(samples, key, box) {
    const list = Array.isArray(samples) ? samples : [];
    const usable = list.filter(s => usablePoint(s, key));
    const out = {empty: true, points: 0, xMin: null, xMax: null, yMax: null, segments: [], xTicks: [], yTicks: []};
    if (!usable.length) return out;
    const xMin = Number.isFinite(list[0]?.ts)?list[0].ts:usable[0].ts;
    const xMax = Number.isFinite(list.at(-1)?.ts)?list.at(-1).ts:usable.at(-1).ts;
    const yMax = axisMax(Math.max(...usable.map(s => s[key])));
    const plotW = box.width - box.padLeft - box.padRight;
    const plotH = box.height - box.padTop - box.padBottom;
    const x = ts => xMax > xMin ? box.padLeft + (ts - xMin) / (xMax - xMin) * plotW : box.padLeft + plotW / 2;
    const y = v => box.height - box.padBottom - Math.min(1, Math.max(0, v / yMax)) * plotH;
    // Walk every sample in order; malformed or missing values break the line.
    let segment = null;
    for (const s of list) {
      if (usablePoint(s, key)) {
        if (!segment) { segment = []; out.segments.push(segment); }
        segment.push([x(s.ts), y(s[key])]);
      } else {
        segment = null;
      }
    }
    out.empty = false;
    out.points = usable.length;
    out.xMin = xMin;
    out.xMax = xMax;
    out.yMax = yMax;
    const withSeconds = (xMax - xMin) < 6 * 3600;
    const tickCount = xMax > xMin ? 4 : 1;
    for (let i = 0; i < tickCount; i++) {
      const ts = tickCount === 1 ? xMin : xMin + (xMax - xMin) * i / (tickCount - 1);
      const label = xMax-xMin >= 86400 ? new Date(ts*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',hour12:false}) : clock(ts,withSeconds);
      out.xTicks.push({x:x(ts),label});
    }
    for (const [value, y] of [[yMax, box.padTop], [yMax / 2, box.padTop + plotH / 2], [0, box.height - box.padBottom]]) {
      out.yTicks.push({y, label: num(value, value >= 10 ? 0 : 2)});
    }
    return out;
  }

  function timingSegments(request) {
    const src = request && typeof request === 'object' ? request : {};
    const ttft = Number.isFinite(src.ttft_ms) && src.ttft_ms >= 0 ? src.ttft_ms : null;
    const duration = Number.isFinite(src.duration_s) && src.duration_s > 0 ? src.duration_s : null;
    if (ttft !== null && duration !== null) {
      const ttftPct = Math.min(100, ttft / 1000 / duration * 100);
      return {mode: 'split', ttftPct, restPct: 100 - ttftPct, ttftMs: ttft, durationS: duration};
    }
    if (duration !== null) return {mode: 'duration', durationS: duration, ttftMs: ttft};
    return {mode: 'unknown', durationS: duration, ttftMs: ttft};
  }

  function diagnostics(samples, options = {}) {
    const latest = latestSample(samples);
    if (!latest) return [];
    const lowGb = Number.isFinite(options.lowHeadroomGb) ? options.lowHeadroomGb : LOW_HEADROOM_GB;
    const out = [];
    if (Number.isFinite(latest.queue) && latest.queue > 0) {
      out.push({level: 'warn', key: 'queue', text: `${num(latest.queue)} ${latest.queue === 1 ? 'request queued' : 'requests queued'}`});
    }
    if (Number.isFinite(latest.headroom_gb) && latest.headroom_gb <= lowGb) {
      out.push({level: 'warn', key: 'memory', text: `Low memory headroom: ${num(latest.headroom_gb, 2)} GB`});
    }
    return out;
  }

  function filterRequests(requests, filters = {}) {
    const list = Array.isArray(requests) ? requests : [];
    const status = filters.status || '';
    const model = filters.model || '';
    return list.filter(r => r && (!status || r.status === status) && (!model || r.model === model));
  }

  // ---- DOM layer (browser only; never touched at load time) ----
  let host = null, root = null, refs = null;
  let timer = null, generation = 0, seq = 0, controller = null;
  let seconds = DEFAULT_SECONDS, model = '', statusFilter = '';
  let lastData = null, listKey = '';

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const svgEl = (name, attrs) => {
    const node = document.createElementNS(CHART_NS, name);
    for (const key of Object.keys(attrs)) node.setAttribute(key, String(attrs[key]));
    return node;
  };
  const samplesOf = () => Array.isArray(lastData && lastData.samples) ? lastData.samples : [];
  const requestsOf = () => Array.isArray(lastData && lastData.requests) ? lastData.requests : [];

  function buildSkeleton() {
    refs = {};
    if (host.id === 'g-trends') {
      root = host;
    } else {
      root = el('div');
      root.id = 'g-trends';
      host.appendChild(root);
    }
    while (root.firstChild) root.removeChild(root.firstChild);

    const head = el('div', 't-head');
    const titles = el('div', 't-titles');
    titles.append(el('h2', 't-title', 'Performance trends'));
    refs.updated = el('span', 't-updated', 'Loading…');
    refs.updated.setAttribute('role', 'status');
    titles.append(refs.updated);
    head.append(titles);
    const controls = el('div', 't-controls');
    refs.window = el('select', 't-window');
    refs.window.setAttribute('aria-label', 'Time window');
    for (const w of WINDOWS) {
      const option = el('option', null, w.label);
      option.value = String(w.seconds);
      refs.window.append(option);
    }
    refs.window.value = String(seconds);
    refs.window.onchange = () => { seconds = Number(refs.window.value); refresh(); };
    refs.model = el('select', 't-model');
    refs.model.setAttribute('aria-label', 'Model filter');
    const allModels = el('option', null, 'All models');
    allModels.value = '';
    refs.model.append(allModels);
    refs.model.onchange = () => { model = refs.model.value; refresh(); };
    controls.append(refs.window, refs.model);
    head.append(controls);
    root.append(head);

    refs.diag = el('div', 't-diag');
    refs.diag.setAttribute('role', 'status');
    refs.diag.hidden = true;
    root.append(refs.diag);

    refs.error = el('p', 't-error');
    refs.error.setAttribute('role', 'alert');
    refs.error.hidden = true;
    root.append(refs.error);

    refs.stats = el('div', 't-stats');
    refs.statRefs = {};
    for (const [name, label, unit] of [
      ['samples', 'TTFT samples', ''], ['requests', 'Requests', ''],
      ['p50', 'TTFT p50', 'ms'], ['p95', 'TTFT p95', 'ms'], ['p99', 'TTFT p99', 'ms']
    ]) {
      const tile = el('div', 't-stat');
      tile.append(el('span', 't-stat-label', label));
      const value = el('b', 't-stat-value', '—');
      const unitEl = el('span', 't-stat-unit', unit);
      tile.append(value, unitEl);
      refs.stats.append(tile);
      refs.statRefs[name] = {value, unit: unitEl};
    }
    root.append(refs.stats);

    refs.charts = el('div', 't-charts');
    refs.chartRefs = METRICS.map(metric => {
      const card = el('section', 't-chart');
      const cardHead = el('div', 't-chart-head');
      cardHead.append(el('h3', 't-chart-title', metric.title));
      cardHead.append(el('span', 't-unit', metric.unit));
      const value = el('b', 't-chart-value', '—');
      cardHead.append(value);
      const svg = document.createElementNS(CHART_NS, 'svg');
      svg.setAttribute('viewBox', `0 0 ${CHART_BOX.width} ${CHART_BOX.height}`);
      svg.setAttribute('role','button');
      svg.setAttribute('tabindex','0');
      svg.onpointermove=e=>cursor(nearest(svg,e));
      svg.onpointerleave=()=>cursor(null);
      svg.onclick=e=>showBucket(nearest(svg,e));
      svg.onblur=()=>cursor(null);
      svg.onkeydown=e=>{
        const list=samplesOf();
        if (!list.length) return;
        const index=selected?list.indexOf(selected):list.length-1;
        if (e.key==='Enter' || e.key===' ') {e.preventDefault();showBucket(list[index]);}
        if (['ArrowLeft','ArrowRight'].includes(e.key)) {
          e.preventDefault();cursor(list[Math.max(0,Math.min(list.length-1,index+(e.key==='ArrowRight'?1:-1)))]);
        }
      };
      const empty = el('p', 't-chart-empty', 'No samples in this window');
      empty.hidden = true;
      card.append(cardHead, svg, empty);
      refs.charts.append(card);
      return {card, svg, value, empty, metric};
    });
    refs.cursor = el('p','t-readout');
    refs.cursor.textContent='Select a point to inspect requests in that interval.';
    root.append(refs.cursor,refs.charts);

    const reqs = el('section', 't-reqs');
    const reqsHead = el('div', 't-reqs-head');
    reqsHead.append(el('h3', 't-reqs-title', 'Recent requests'));
    refs.count = el('span', 't-count');
    refs.statusSelect = el('select', 't-status');
    refs.statusSelect.setAttribute('aria-label', 'Filter requests by status');
    for (const [value, label] of [['', 'All statuses'], ['completed', 'Completed'], ['cancelled', 'Cancelled']]) {
      const option = el('option', null, label);
      option.value = value;
      refs.statusSelect.append(option);
    }
    refs.statusSelect.value = statusFilter;
    refs.statusSelect.onchange = () => { statusFilter = refs.statusSelect.value; renderRequests(); };
    reqsHead.append(refs.count, refs.statusSelect);
    reqs.append(reqsHead);
    refs.list = el('div', 't-list');
    refs.listEmpty = el('p', 't-empty', 'No requests recorded in this window yet.');
    refs.listEmpty.setAttribute('role', 'status');
    refs.listEmpty.hidden = true;
    reqs.append(refs.list, refs.listEmpty);
    root.append(reqs);
  }

  function setStat(ref, value, digits = 0) {
    ref.value.textContent = Number.isFinite(value) ? num(value, digits) : '—';
  }

  function renderStats() {
    const data = lastData && typeof lastData === 'object' ? lastData : {};
    setStat(refs.statRefs.samples, data.ttft?.count);
    setStat(refs.statRefs.requests, data.request_count);
    const ttft = data.ttft && typeof data.ttft === 'object' ? data.ttft : {};
    setStat(refs.statRefs.p50, ttft.p50, 1);
    setStat(refs.statRefs.p95, ttft.p95, 1);
    setStat(refs.statRefs.p99, ttft.p99, 1);
  }

  function renderDiag() {
    const lowHeadroomGb=Number(localStorage.getItem('alert-memory')??1);
    const queue=Number(localStorage.getItem('alert-queue')??2);
    const items = diagnostics(samplesOf(),{lowHeadroomGb}).filter(i=>i.key==='queue' ?
      queue>0 && latestSample(samplesOf()).queue>=queue : lowHeadroomGb>0);
    refs.diag.textContent = '';
    refs.diag.hidden = items.length === 0;
    for (const item of items) refs.diag.append(el('span', `t-diag-item t-${item.level}`, item.text));
  }

  function renderModels(models) {
    const list = (Array.isArray(models) ? models : []).filter(m => typeof m === 'string' && m);
    const current = list.includes(model) ? model : '';
    refs.model.textContent = '';
    const allModels = el('option', null, 'All models');
    allModels.value = '';
    refs.model.append(allModels);
    for (const name of list) {
      const option = el('option', null, name);
      option.value = name;
      refs.model.append(option);
    }
    refs.model.value = current;
    if (current !== model) {
      model = current; // selected model left the window; refetch against the UI state
      refresh();
    }
  }

  let selected=null;
  function nearest(svg,event) {
    const rows=samplesOf();
    if (!rows.length) return null;
    const rect=svg.getBoundingClientRect();
    const {width,padLeft,padRight}=CHART_BOX;
    const fraction=((event.clientX-rect.left)*width/rect.width-padLeft)/(width-padLeft-padRight);
    const ts=rows[0].ts+fraction*(rows.at(-1).ts-rows[0].ts);
    return rows.reduce((a,b)=>Math.abs(a.ts-ts)<Math.abs(b.ts-ts)?a:b);
  }
  function cursor(point) {
    selected=point;
    const rows=samplesOf();
    refs.cursor.textContent=point ? new Date(point.ts*1000).toLocaleString()+' · '+point.n+' samples · Click for requests' :
      'Select a point to inspect requests in that interval.';
    for (const {svg,metric,value} of refs.chartRefs) {
      svg.querySelector('.t-guide')?.remove();
      value.textContent=num((point||rows.at(-1))?.[metric.key],metric.digits);
      if (!point) continue;
      const {width,padLeft,padRight,height,padTop,padBottom}=CHART_BOX;
      const ratio=rows.length>1?(point.ts-rows[0].ts)/(rows.at(-1).ts-rows[0].ts):.5;
      const x=padLeft+(width-padLeft-padRight)*ratio;
      svg.append(svgEl('line',{class:'t-guide',x1:x,x2:x,y1:padTop,y2:height-padBottom,stroke:'var(--lav)','stroke-dasharray':'3 3'}));
    }
  }
  async function showBucket(point) {
    if (!point) return;
    const dialog=document.getElementById('g-dialog'), body=document.getElementById('g-info');
    const title=el('h2',null,'Requests at '+clock(point.ts));
    body.replaceChildren(title);
    dialog.showModal();
    try {
      const response=await fetch(buildUrl(seconds,model)+'&at='+point.ts);
      if(!response.ok) throw Error();
      const data=await response.json();
      if(!title.isConnected || !dialog.open) return;
      body.append(el('p',null,`${data.request_count} finished in this ${num(seconds/180,2)} s interval. Showing ${data.requests.length}.`));
      for (const r of data.requests) {
        const link=el('button','t-inspect',`#${r.id} · ${r.status} · ${num(r.output_tokens)} tokens`);
        link.onclick=()=>{dialog.close();graphite.inspect(r);};
        body.append(link);
      }
    } catch {if(title.isConnected) body.append(el('p',null,'Interval unavailable.'));}
  }
  function renderChart(chart) {
    const {svg, metric} = chart;
    const samples = samplesOf();
    const series=[];
    for(const sample of samples){
      if(series.length && sample.ts-series.at(-1).ts>Math.max(5,lastData.bin_seconds*1.5)) series.push(null);
      series.push(sample);
    }
    const c = chartData(series, metric.key, CHART_BOX);
    const latest = latestSample(samples);
    const latestText = latest && Number.isFinite(latest[metric.key]) ? num(latest[metric.key], metric.digits) : '—';
    chart.value.textContent = latestText;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    svg.setAttribute('aria-label',
      `${metric.title} trend, ${metric.unit}. Latest ${latestText} ${metric.unit}. ${c.points} samples plotted.`);
    chart.empty.hidden = !c.empty;
    svg.style.display = c.empty ? 'none' : '';
    if (c.empty) return;
    const baseline = CHART_BOX.height - CHART_BOX.padBottom;
    for (const tick of c.yTicks) {
      svg.append(svgEl('line', {x1: CHART_BOX.padLeft, x2: CHART_BOX.width - CHART_BOX.padRight, y1: tick.y, y2: tick.y, class: 't-grid'}));
      const label = svgEl('text', {x: CHART_BOX.padLeft - 6, y: tick.y + 3, 'text-anchor': 'end', class: 't-axis'});
      label.textContent = tick.label;
      svg.append(label);
    }
    for (const tick of c.xTicks) {
      const anchor = tick.x > CHART_BOX.width - 60 ? 'end' : tick.x < 60 ? 'start' : 'middle';
      const label = svgEl('text', {x: tick.x, y: CHART_BOX.height - 5, 'text-anchor': anchor, class: 't-axis'});
      label.textContent = tick.label;
      svg.append(label);
    }
    const round = v => Math.round(v * 10) / 10;
    for (const segment of c.segments) {
      if (segment.length === 1) {
        svg.append(svgEl('circle', {cx: round(segment[0][0]), cy: round(segment[0][1]), r: 3, class: 't-dot'}));
        continue;
      }
      const points = segment.map(p => `${round(p[0])},${round(p[1])}`).join(' ');
      svg.append(svgEl('polygon', {
        points: `${round(segment[0][0])},${baseline} ${points} ${round(segment[segment.length - 1][0])},${baseline}`,
        class: 't-area'
      }));
      svg.append(svgEl('polyline', {points, class: 't-line'}));
    }
  }

  function buildRow(r) {
    const row = el('div', 't-row');
    row.append(el('span', 't-row-id', Number.isFinite(r.id) ? '#' + String(r.id) : '#—'));
    row.append(el('span', 't-row-model', typeof r.model === 'string' && r.model ? r.model : '—'));
    const pillClass = r.status === 'completed' ? 'is-ok' : r.status === 'cancelled' ? 'is-warn' : 'is-dim';
    const pillText = r.status === 'completed' ? 'Completed'
      : r.status === 'cancelled' ? 'Cancelled'
      : typeof r.status === 'string' && r.status ? r.status : '—';
    row.append(el('span', 't-pill ' + pillClass, pillText));
    row.append(el('span', 't-row-time', clock(r.end_time)));
    const bar = el('span', 't-bar');
    const timing = timingSegments(r);
    if (timing.mode === 'split') {
      const ttftSeg = el('span', 't-bar-ttft');
      ttftSeg.style.width = timing.ttftPct + '%';
      ttftSeg.title = `TTFT ${num(timing.ttftMs, 1)} ms`;
      const restSeg = el('span', 't-bar-rest');
      restSeg.style.width = timing.restPct + '%';
      restSeg.title = `Remaining observed ${num(Math.max(0, timing.durationS - timing.ttftMs / 1000), 2)} s`;
      bar.append(ttftSeg, restSeg);
    } else if (timing.mode === 'duration') {
      const seg = el('span', 't-bar-dur');
      seg.title = `Observed ${num(timing.durationS, 2)} s · TTFT unknown`;
      bar.append(seg);
    } else {
      bar.append(el('span', 't-bar-none'));
      bar.title = 'Timing unknown';
    }
    row.append(bar);
    row.append(el('span', 't-row-ttft', Number.isFinite(r.ttft_ms) ? num(r.ttft_ms, 1) + ' ms' : '—'));
    row.append(el('span', 't-row-tok', Number.isFinite(r.tok_s) ? num(r.tok_s, 1) + ' tok/s' : '—'));
    row.title = [
      `Request ${r.id}`, r.model, r.status,
      `Input ${num(r.input_tokens)}`, `Cached ${num(r.cached_tokens)}`, `Output ${num(r.output_tokens)}`,
      Number.isFinite(r.duration_s) ? `Duration ${num(r.duration_s, 2)} s` : 'Duration unknown'
    ].filter(Boolean).join(' · ');
    row.tabIndex=0;
    row.setAttribute('role','button');
    row.onclick=()=>graphite.inspect(r);
    row.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();row.click();}};
    return row;
  }

  function renderRequests() {
    const all = requestsOf();
    const shown = filterRequests(all, {status: statusFilter, model});
    const key = JSON.stringify([statusFilter, model, shown]);
    if (key === listKey) return;
    listKey = key;
    refs.count.textContent = all.length
      ? (shown.length === all.length ? `${all.length} requests` : `${shown.length} of ${all.length} requests`)
      : '';
    while (refs.list.firstChild) refs.list.removeChild(refs.list.firstChild);
    refs.listEmpty.hidden = shown.length > 0;
    refs.listEmpty.textContent = all.length
      ? 'No requests match the current filters.'
      : 'No requests recorded in this window yet.';
    for (const r of shown) refs.list.append(buildRow(r));
  }

  function renderAll() {
    renderStats();
    renderDiag();
    for (const chart of refs.chartRefs) renderChart(chart);
    cursor(null);
    renderRequests();
  }

  function refresh() {
    if (typeof fetch !== 'function' || !refs) return;
    if (controller) controller.abort();
    const gen = generation;
    const mySeq = ++seq;
    controller = typeof AbortController === 'function' ? new AbortController() : null;
    const options = {cache: 'no-store'};
    if (controller) options.signal = controller.signal;
    fetch(buildUrl(seconds, model), options)
      .then(response => {
        if (response.ok) return response.json();
        return response.json().catch(() => ({})).then(body => {
          const error = new Error(body && typeof body.error === 'string' && body.error ? body.error : 'HTTP ' + response.status);
          error.httpStatus = response.status;
          throw error;
        });
      })
      .then(data => {
        if (gen !== generation || mySeq !== seq) return; // stale: a newer request or hide() won
        controller = null;
        lastData = data && typeof data === 'object' ? data : null;
        refs.error.hidden = true;
        refs.updated.textContent = 'Updated ' + clock(Date.now() / 1000);
        renderModels(Array.isArray(lastData.models) ? lastData.models : []);
        renderAll();
      })
      .catch(error => {
        if (error && error.name === 'AbortError') return;
        if (gen !== generation || mySeq !== seq) return;
        controller = null;
        refs.updated.textContent = 'Update failed';
        refs.error.hidden = false;
        refs.error.textContent = 'Telemetry unavailable'
          + (error && Number.isFinite(error.httpStatus) ? ` (HTTP ${error.httpStatus})` : '')
          + (error && error.message ? `: ${error.message}` : '');
        if (!lastData) renderAll(); // nothing on screen yet: show the empty states
      });
  }

  function mount(element) {
    if (!element || typeof element.appendChild !== 'function') return;
    if (timer) { clearInterval(timer); timer = null; }
    generation++; // discard any in-flight response from a previous mount
    const reusable = host === element && root && root.isConnected;
    if (!reusable) {
      if (root && root !== host && root.parentNode) root.parentNode.removeChild(root);
      host = element;
      buildSkeleton();
    }
    element.hidden = false;
    refresh();
    timer = setInterval(refresh, POLL_MS);
  }

  function hide() {
    if (timer) { clearInterval(timer); timer = null; }
    generation++; // discard in-flight responses while hidden
    if (controller) { controller.abort(); controller = null; }
    if (host && host.isConnected) host.hidden = true;
  }

  return {
    mount, hide, refresh,
    num, clock, windowLabel, buildUrl, latestSample, axisMax, chartData, timingSegments, diagnostics, filterRequests,
    WINDOWS, METRICS, POLL_MS, DEFAULT_SECONDS, LOW_HEADROOM_GB
  };
})();
if(typeof module!=='undefined' && module.exports) module.exports=trends;