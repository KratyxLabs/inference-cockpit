const test = require('node:test');
const assert = require('node:assert/strict');
const {advice, compare, csv} = require('../static/lab.js');
const run = {model:'a', bench_id:'1',config:{generation_length:64,context_profile:'code_python', warmup_mode:'quick'},
    results:[{prompt_length:1024,wall_tps:100}],batch_results:[{prompt_length:1024,batch_size:2,wall_tps:195},{prompt_length:1024,batch_size:4,wall_tps:200}]};
test('smallest batch within 5 percent of best for same prompt only',()=>{
  assert.equal(advice(run),2);
  assert.equal(advice({...run,batch_results:[]}),null);
  assert.equal(advice({...run, results:[...run.results,{prompt_length:8192,wall_tps:900}]}),2);
});
test('requires comparable workload',()=>{
  assert.equal(compare(run,{...run,config:{...run.config,generation_length:128}},run.results[0]),null);
  assert.equal(compare(run,{...run,results:[{prompt_length:1024,wall_tps:125}]},run.results[0]),-20);
  assert.equal(compare(run,run,run.batch_results[0]),0);
});
test('export includes singles and batches',()=>assert.equal(csv(run).trim().split('\n').length,4));
