const test = require('node:test');
const assert = require('node:assert/strict');
const memory = require('../static/memory.js');
const host = {total_gb:64, used_gb:40, free_gb:6, available_gb:24, platform:'darwin', cpu:'Apple M2'};
const engine = {gov_limit_gb:32, gov_charged_gb:21, gov_headroom_gb:11, mem_current_gb:18};
test('local unified memory splits actual use, not budget', () => {
  const result=memory.parts(host, engine, true);
  assert.deepEqual(result.system,[18,22,24]);
  assert.deepEqual(result.budget,[21,11]);
});
test('never subtract remote or discrete GPU use, never invent missing data',()=>{
  assert.deepEqual(memory.parts(host,engine,false).system,[null,40,24]);
  assert.deepEqual(memory.parts({...host,platform:'linux'},engine,true).system,[null,40,24]);
  assert.deepEqual(memory.parts({},null,false).system,[null,null,null]);
});
