const {test}=require('node:test');
const assert=require('node:assert/strict');
const {diagnose}=require('../static/monitor.js');
const healthy={ready:true,gov_headroom_gb:3,sched_queued:0,thermal_state:'nominal'};
test('alerts use explicit thresholds and ignore absent metrics',()=>{
  assert.deepEqual(diagnose(healthy,1,2),[]);
  assert.deepEqual(diagnose({ready:true},1,2),[]);
  assert.equal(diagnose({...healthy,gov_headroom_gb:.2,sched_queued:3},1,2).length,2);
  assert.equal(diagnose({...healthy,gov_headroom_gb:.2,sched_queued:3},0,0).length,0);
  assert.match(diagnose({...healthy,storage_error:true},0,0)[0],/storage/i);
});
