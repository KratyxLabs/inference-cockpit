const test = require('node:test');
const assert = require('node:assert/strict');
const source = require('node:fs').readFileSync(require('node:path').join(__dirname, '../dashboard.py'), 'utf8');
const vm = require('node:vm');

test('history options follow usage even with no loaded models', async () => {
  const selector = {value:'old', options:[], set innerHTML(_) {this.options=[]; this.value='';},
    appendChild(o) {this.options.push(o.value);}};
  const noop = () => {};
  const context = {window:{selectedModel:'old'}, graphite:{render:noop}, memoryPanel:{update:noop}, updateScopeButtons:noop,
    updateNavStatus:noop, updateServerStatus:noop,
    document:{getElementById:id=>id==='model-selector'?selector:{}, createElement:()=>({})}};
  const populate = source.slice(source.indexOf('function populateModelSelector'), source.indexOf('async function clearStats'));
  const tick = source.slice(source.indexOf('async function tick('), source.indexOf('// Stat tiles - matching'));
  await vm.runInNewContext(`${populate}\n${tick}} finally {} }\ntick({uptime_s:1,models:[],usage_models:[{id:'Unattributed'}]})`,context);
  assert.deepEqual(selector.options,['Unattributed']);
  assert.equal(context.window.selectedModel,'');
});
