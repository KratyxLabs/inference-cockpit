const test = require('node:test');
const assert = require('node:assert/strict');
const T = require('../static/trends.js');

const near = (a, b, eps = 1e-6) => assert.ok(Math.abs(a - b) < eps, `${a} !~ ${b}`);
const clockRe = /^\d{2}:\d{2}:\d{2}$/;
const clockShortRe = /^\d{2}:\d{2}$/;

test('exposes mount and hide plus tuning constants', () => {
  assert.equal(typeof T.mount, 'function');
  assert.equal(typeof T.hide, 'function');
  assert.equal(T.POLL_MS, 10000);
  assert.equal(T.DEFAULT_SECONDS, 900);
  assert.equal(T.LOW_HEADROOM_GB, 1);
  assert.deepEqual(T.WINDOWS.map(w => w.seconds), [300, 900, 3600, 21600, 86400, 604800]);
  assert.ok(T.WINDOWS.every(w => typeof w.label === 'string' && w.label.length > 0));
  // metric keys must match the samples fields of the telemetry contract
  assert.deepEqual(T.METRICS.map(m => m.key), ['gen_tps', 'cache_pct', 'queue', 'active', 'headroom_gb', 'ttft_p95']);
});

test('buildUrl targets /api/telemetry and URL-encodes the optional model', () => {
  assert.equal(T.buildUrl(900), '/api/telemetry?seconds=900');
  assert.equal(T.buildUrl(300, 'Qwen 3 8B'), '/api/telemetry?seconds=300&model=Qwen%203%208B');
  assert.equal(T.buildUrl(86400, 'a/b c'), '/api/telemetry?seconds=86400&model=a%2Fb%20c');
  assert.equal(T.buildUrl(900, ''), '/api/telemetry?seconds=900');
  assert.equal(T.buildUrl(900, null), '/api/telemetry?seconds=900');
});

test('windowLabel names known windows and falls back gracefully', () => {
  assert.equal(T.windowLabel(900), '15 min');
  assert.equal(T.windowLabel(604800), '7 days');
  assert.equal(T.windowLabel(120), '2 min');
  assert.equal(T.windowLabel(45), '45 s');
  assert.equal(T.windowLabel('x'), '—');
});

test('num formats numbers and keeps unknowns unknown', () => {
  assert.equal(T.num(1234.5, 1), '1,234.5');
  assert.equal(T.num(1234.5), '1,235');
  assert.equal(T.num(0), '0');
  assert.equal(T.num(null), '—');
  assert.equal(T.num(undefined), '—');
  assert.equal(T.num(NaN), '—');
  assert.equal(T.num(Infinity), '—');
  assert.equal(T.num('12'), '—');
});

test('clock renders local time with seconds or minutes only', () => {
  assert.match(T.clock(1700000000), clockRe);
  assert.match(T.clock(1700000000, false), clockShortRe);
  assert.equal(T.clock(null), '—');
  assert.equal(T.clock('x'), '—');
  assert.equal(T.clock(NaN), '—');
});

test('latestSample returns the final sample or null', () => {
  assert.equal(T.latestSample([]), null);
  assert.equal(T.latestSample(null), null);
  const last = {ts: 5};
  assert.equal(T.latestSample([{ts: 1}, last]), last);
});

test('axisMax rounds up to a clean half-decade step', () => {
  assert.equal(T.axisMax(271.5), 300);
  assert.equal(T.axisMax(12), 15);
  near(T.axisMax(0.42), 0.45);
  assert.equal(T.axisMax(0), 1);
  assert.equal(T.axisMax(-3), 1);
  assert.equal(T.axisMax(NaN), 1);
  assert.equal(T.axisMax(null), 1);
});

test('timingSegments splits TTFT from the remaining observed duration', () => {
  const split = T.timingSegments({ttft_ms: 200, duration_s: 4});
  assert.equal(split.mode, 'split');
  near(split.ttftPct, 5);
  near(split.restPct, 95);
  assert.equal(split.ttftMs, 200);
  assert.equal(split.durationS, 4);
});

test('timingSegments clamps an overlong TTFT and honours zero', () => {
  const over = T.timingSegments({ttft_ms: 500, duration_s: 0.4});
  assert.equal(over.mode, 'split');
  assert.equal(over.ttftPct, 100);
  assert.equal(over.restPct, 0);
  const zero = T.timingSegments({ttft_ms: 0, duration_s: 2});
  assert.equal(zero.mode, 'split');
  assert.equal(zero.ttftPct, 0);
  near(zero.restPct, 100);
});

test('timingSegments keeps unknowns unknown', () => {
  assert.equal(T.timingSegments({ttft_ms: null, duration_s: 4}).mode, 'duration');
  const noDur = T.timingSegments({ttft_ms: 200, duration_s: null});
  assert.equal(noDur.mode, 'unknown');
  assert.equal(noDur.ttftMs, 200);
  assert.equal(T.timingSegments({ttft_ms: -1, duration_s: 4}).mode, 'duration');
  assert.equal(T.timingSegments({ttft_ms: 0, duration_s: 0}).mode, 'unknown');
  assert.equal(T.timingSegments({}).mode, 'unknown');
  assert.equal(T.timingSegments(null).mode, 'unknown');
});

test('diagnostics flags queueing and low headroom from the latest sample only', () => {
  assert.deepEqual(T.diagnostics([]), []);
  assert.deepEqual(T.diagnostics(null), []);
  assert.deepEqual(T.diagnostics([{queue: 9, headroom_gb: 0.1}, {queue: 0, headroom_gb: 8}]), []);
  const queued = T.diagnostics([{queue: 3, headroom_gb: 8}]);
  assert.equal(queued.length, 1);
  assert.equal(queued[0].key, 'queue');
  assert.ok(queued[0].text.includes('3 requests queued'));
  assert.ok(T.diagnostics([{queue: 1, headroom_gb: 8}])[0].text.includes('1 request queued'));
  const mem = T.diagnostics([{queue: 0, headroom_gb: 0.4}]);
  assert.equal(mem.length, 1);
  assert.equal(mem[0].key, 'memory');
  assert.ok(mem[0].text.includes('Low memory headroom'));
  assert.ok(mem[0].text.includes('GB'));
  const both = T.diagnostics([{queue: 2, headroom_gb: 0.2}]);
  assert.deepEqual(both.map(d => d.key), ['queue', 'memory']);
  assert.equal(T.diagnostics([{queue: 0, headroom_gb: 4}], {lowHeadroomGb: 5})[0].key, 'memory');
  assert.deepEqual(T.diagnostics([{queue: 0, headroom_gb: null}]), []);
});

test('filterRequests filters by status and model without mutating the source', () => {
  const rows = [
    {id: 1, status: 'completed', model: 'a'},
    {id: 2, status: 'cancelled', model: 'b'},
    {id: 3, status: 'completed', model: 'b'}
  ];
  assert.equal(T.filterRequests(rows, {}).length, 3);
  assert.equal(T.filterRequests(rows, {status: 'completed'}).length, 2);
  assert.equal(T.filterRequests(rows, {status: 'cancelled'}).length, 1);
  assert.deepEqual(T.filterRequests(rows, {model: 'b'}).map(r => r.id), [2, 3]);
  assert.deepEqual(T.filterRequests(rows, {status: 'completed', model: 'b'}).map(r => r.id), [3]);
  assert.deepEqual(T.filterRequests(rows, {model: 'zz'}), []);
  assert.deepEqual(T.filterRequests(null), []);
  assert.deepEqual(T.filterRequests(undefined, {status: 'x'}), []);
  assert.equal(rows.length, 3);
});

const box = {width: 320, height: 120, padLeft: 34, padRight: 8, padTop: 8, padBottom: 20};

test('chartData maps samples into plot coordinates with ticks', () => {
  const samples = [{ts: 100, gen_tps: 10}, {ts: 200, gen_tps: 20}, {ts: 300, gen_tps: 30}];
  const c = T.chartData(samples, 'gen_tps', box);
  assert.equal(c.empty, false);
  assert.equal(c.points, 3);
  assert.equal(c.xMin, 100);
  assert.equal(c.xMax, 300);
  assert.equal(c.yMax, 30);
  assert.equal(c.segments.length, 1);
  assert.equal(c.segments[0].length, 3);
  near(c.segments[0][0][0], 34);   // first x at left pad
  near(c.segments[0][0][1], 100 - (10 / 30) * 92); // y for 10 of 30
  near(c.segments[0][2][0], 312);  // last x at right edge
  near(c.segments[0][2][1], 8);    // max value at top pad
  assert.equal(c.xTicks.length, 4);
  near(c.xTicks[0].x, 34);
  near(c.xTicks[3].x, 312);
  assert.match(c.xTicks[0].label, clockRe);
  assert.equal(c.yTicks.length, 3);
  assert.equal(c.yTicks[0].label, '30');
  assert.equal(c.yTicks[1].label, '15');
  assert.equal(c.yTicks[2].label, '0');
  near(c.yTicks[0].y, 8);
  near(c.yTicks[2].y, 100);
});

test('chartData splits segments around gaps and malformed samples', () => {
  const gap = T.chartData([{ts: 100, gen_tps: 10}, {ts: 200, gen_tps: null}, {ts: 300, gen_tps: 30}], 'gen_tps', box);
  assert.equal(gap.segments.length, 2);
  assert.equal(gap.segments[0].length, 1);
  assert.equal(gap.segments[1].length, 1);
  assert.equal(gap.points, 2);
  const bad = T.chartData([{ts: 100, gen_tps: 10}, {ts: 'x', gen_tps: 20}, {ts: 300, gen_tps: 30}], 'gen_tps', box);
  assert.equal(bad.segments.length, 2);
  assert.equal(bad.xMin, 100);
  assert.equal(bad.xMax, 300);
});

test('chartData reports empty states without inventing points', () => {
  for (const input of [[], null, undefined]) {
    const c = T.chartData(input, 'gen_tps', box);
    assert.equal(c.empty, true);
    assert.deepEqual(c.segments, []);
  }
  assert.equal(T.chartData([{ts: 1, gen_tps: null}], 'gen_tps', box).empty, true);
  assert.equal(T.chartData([{ts: 1, gen_tps: 5}], 'queue', box).empty, true);
});

test('chartData centres a single sample and baselines zeros', () => {
  const one = T.chartData([{ts: 100, gen_tps: 5}], 'gen_tps', box);
  assert.equal(one.segments.length, 1);
  assert.equal(one.segments[0].length, 1);
  near(one.segments[0][0][0], 34 + (312 - 34) / 2); // centred when domain has no span
  near(one.segments[0][0][1], 8);
  assert.equal(one.xTicks.length, 1);
  assert.match(one.xTicks[0].label, clockRe);
  const zero = T.chartData([{ts: 1, gen_tps: 0}, {ts: 2, gen_tps: 0}], 'gen_tps', box);
  assert.equal(zero.yMax, 1);
  near(zero.segments[0][0][1], 100); // baseline
  near(zero.segments[0][1][1], 100);
});
