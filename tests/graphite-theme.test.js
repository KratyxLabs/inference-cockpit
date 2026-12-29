const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const source = fs.readFileSync(require('node:path').join(__dirname,'../static/graphite-legacy.css'),'utf8');
test('Graphite overrides are scoped and self-contained', () => {
  assert.doesNotMatch(source, /@import|url\(|display:\s*none|visibility:\s*hidden/i);
  const css=source.replace(/\/\*[\s\S]*?\*\//g,'');
  for (const [, selector] of css.matchAll(/([^{}]+)\{/g)) {
    if (selector.trim().startsWith('@media')) continue;
    for (const part of selector.replace(/:(?:is|not)\([^)]*\)/g,'').split(','))
      assert.match(part,/\.ui-graphite\b/, part);
  }
});
test('selection uses semantics instead of inline color matching',()=>{
  assert.match(source,/aria-pressed/);
  assert.match(source,/:focus-visible/);
  assert.doesNotMatch(source,/style\*=/);
});
