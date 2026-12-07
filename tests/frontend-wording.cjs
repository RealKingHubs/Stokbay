'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('templates/index.html', 'utf8');
const app = fs.readFileSync('static/app.js', 'utf8');
const sw = fs.readFileSync('static/sw.js', 'utf8');
const form = html.slice(html.indexOf('<dialog id="product-dialog">'), html.indexOf('<dialog id="adjust-dialog">'));
test('product questions explain per-item prices, code and the zero-inclusive low stock setting', () => {
  for (const text of ['How many items do you have now?', 'Show stock as low when this many items are left', 'How much will you sell each item for?', 'What did you pay for each item?', 'A unique code', 'not the total for a batch', 'Leave blank if unknown', 'mark stock as low when 5 or fewer are left', '5 or fewer', 'Enter 0', 'No messages are sent']) assert(form.includes(text), text);
  assert.match(form, /name="reorder_level"[^>]*value="0"/);
  assert.match(form, /name="reorder_level"[^>]*aria-describedby="low-stock-hint"/);
  assert(!form.includes('SKU'));
});
test('low-stock boundary and unknown values are unchanged', () => {
  const fn = app.slice(app.indexOf('function status('), app.indexOf('function badge('));
  const status = vm.runInNewContext(`${fn};status`);
  assert.equal(status({quantity: 5, reorder_level: 5})[0], 'Low stock');
  assert.equal(status({quantity: 6, reorder_level: 5})[0], 'In stock');
  assert.equal(status({quantity: 0, reorder_level: 0})[0], 'Out of stock');
  assert.equal(status({quantity: null, reorder_level: 5})[0], 'Check saved changes');
});
test('editing hides quantity and purchase cost but keeps threshold', () => {
  const edit = app.slice(app.indexOf('function editProduct('), app.indexOf('function fCostEnabled('));
  assert.match(edit, /f\.elements\.reorder_level\.value = product\.reorder_level/);
  assert.match(edit, /\$\('#initial-quantity-label'\)\.hidden = true/);
  assert.match(edit, /\$\('#purchase-cost-label'\)\.hidden = true/);
  assert.match(sw, /\$\{prefix\}v\d+/);
});
