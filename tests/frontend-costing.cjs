'use strict';
// Lightweight frontend contract checks; run with: node --test tests/frontend-costing.cjs
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const app = fs.readFileSync('static/app.js','utf8');
const html = fs.readFileSync('templates/index.html','utf8');
const span = (start,end) => { const at = app.indexOf(start); return app.slice(at,app.indexOf(end,at)); };
const helpers = `${span('const esc =', 'const date =')}\n${span('function parsePrice(', "$('#product-form')")}\n${span('const reportNumber =', 'function displayReport(')}\n`;
function evaluate(code, context={}) { return vm.runInNewContext(`${helpers}\n${code}`,context); }
test('decimal costs distinguish blank, zero, precise and invalid', () => {
  const result = evaluate(`['', '0', '0.00', '1.2', '1.23', '1.234', '-1'].map(parsePrice)`);
  assert.equal(Number.isNaN(result[0]),true); assert.equal(result[1],0); assert.equal(result[2],0);
  assert.equal(result[3],120); assert.equal(result[4],123); assert(Number.isNaN(result[5])); assert(Number.isNaN(result[6]));
});
test('unknown amounts and negative profits are not represented as zero', () => {
  assert.equal(evaluate('costMoney(null)'), 'Unknown'); assert.equal(evaluate('costMoney(undefined)'), 'Unknown');
  assert.match(evaluate('costMoney(0)'), /0\.00/);
  assert.match(evaluate('profitMoney(-123)'), /loss/); assert.equal(evaluate('profitMoney(null)'), 'Unknown');
});
test('money formatting preserves cents and refuses unsafe integer displays', () => {
  assert.equal(evaluate('money(9007199254740991)'), '90,071,992,547,409.91');
  assert.equal(evaluate('money(9007199254740992)'), 'Amount exceeds display limit');
  assert.equal(evaluate('money(-123)'), '-1.23');
});
test('report breakdown escapes labels, preserves unknown values, and marks losses', () => {
  const output = evaluate(`productSummaryTable([{name:'<script>alert(1)</script>', sku:'x&y',units:2,revenue_cents:100,cost_total_cents:null,gross_profit_cents:null,unknown_cost_units:1},{name:'Known',sku:'S',units:1,revenue_cents:100,cost_total_cents:200,gross_profit_cents:-100,unknown_cost_units:0}])`);
  assert(!output.includes('<script>')); assert(output.includes('&lt;script&gt;')); assert(output.includes('x&amp;y'));
  assert.match(output,/Unknown/); assert.match(output,/loss/); assert.match(output,/Unknown cost units/);
  assert.match(evaluate('productSummaryTable(undefined)'),/unavailable/);
});
test('restock cost is in durable body and omitted on direct negative corrections', () => {
  assert.match(app,/body:\{delta,reason,purchase_cost_cents:purchase,client_adjustment_id:id,product_token:f\.dataset\.productToken\}/);
  assert.match(app,/emptyQueueAction\(ctx, \(\) => api\(`\/api\/products\/\$\{productId\}\/adjust`,\{method:'POST',body:\{delta,reason\}\}\)\)/);
  assert.match(app,/costMoney\(entry\.body\.purchase_cost_cents\)/);
});
test('cost correction is online only, confirms all stock and validates queue under the sync lock', async () => {
  assert.match(html,/all current stock/i); assert.match(html,/past sales stay unchanged/i); assert.match(html,/name="confirmed" type="checkbox" required/);
  assert.match(app,/navigator\.locks\.request\(`stockroom-sync:\$\{ctx\.account\}`/);
  assert.match(app,/\(await db\.list\(ctx\.account\)\)\.length/);
  assert.match(app,/\/set-cost`,\{method:'POST',body:\{purchase_cost_cents:purchase\}\}/);
});
