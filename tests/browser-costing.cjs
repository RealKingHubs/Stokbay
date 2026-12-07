'use strict';
// Against an isolated test server: BASE_URL=http://127.0.0.1:18765 node tests/browser-costing.cjs
const assert = require('node:assert/strict');
const puppeteer = require(process.env.PUPPETEER_MODULE || 'puppeteer-core');
const base = process.env.BASE_URL || 'http://127.0.0.1:18765';
(async () => {
 const browser = await puppeteer.launch({executablePath:process.env.CHROME || '/usr/bin/chromium',headless:true,args:['--no-sandbox']});
 const page = await browser.newPage(), errors = [];
 page.on('pageerror', e => errors.push(e.message)); page.on('dialog', d => d.accept());
 const value = (sel,v) => page.$eval(sel,(e,v) => {e.value=v; e.dispatchEvent(new Event('input',{bubbles:true}));},v);
 const wait = fn => page.waitForFunction(fn, {timeout:15000});
 try {
  await page.goto(base); await page.waitForSelector('#auth:not([hidden])'); await page.click('[data-auth=register]');
  for (const [k,v] of Object.entries({company:'Costing Test',name:'Owner',email:`cost${Date.now()}@example.org`,password:'testing-password-123'})) await value(`#auth-form [name=${k}]`,v);
  await page.click('#auth-form button[type=submit]'); await page.waitForSelector('#workspace:not([hidden])');
  await page.click('#trust-device'); await wait(()=>document.querySelector('#trust-device').hidden); await page.evaluate(()=>navigator.serviceWorker.ready); await wait(()=>!!navigator.serviceWorker.controller);
  await page.click('[data-view=products]'); await page.click('#add-product');
  for (const [k,v] of Object.entries({name:'Case',sku:'CASE1',price:'5.00',quantity:'2',purchase_cost:'2.00',reorder_level:'0'})) await value(`#product-form [name=${k}]`,v);
  await page.click('#product-form button[type=submit]'); await wait(()=>document.querySelector('#products-list').textContent.includes('Case'));
  await page.setOfflineMode(true); await wait(()=>document.querySelector('#sync-status').textContent.includes('Offline'));
  await page.click('[data-action=adjust]'); await value('#adjust-form [name=delta]','4'); await value('#adjust-form [name=reason]','Delivery'); await value('#adjust-form [name=purchase_cost]','3.00'); await page.click('#adjust-form button[type=submit]'); await wait(()=>!document.querySelector('#adjust-dialog').open);
  await page.click('[data-view=sales]'); await page.click('#new-sale'); await page.waitForSelector('#sale-dialog[open]'); await page.select('.sale-product',await page.$eval('.sale-product option:nth-child(2)',e=>e.value)); await value('.sale-qty','3'); await page.click('#sale-form button[type=submit]'); await wait(()=>!document.querySelector('#sale-dialog').open);
  let queued=await page.evaluate(async()=>{const h=await stockroomOffline.hint();return stockroomOffline.list(stockroomOffline.scope(h));}); assert.equal(queued.length,2); assert.equal(queued[0].body.purchase_cost_cents,300);
  await page.reload(); await page.waitForSelector('#workspace:not([hidden])'); await page.setOfflineMode(false); await page.click('#sync-now');
  await wait(async()=>{const h=await stockroomOffline.hint();return h && (await stockroomOffline.list(stockroomOffline.scope(h))).length===0});
  const session=await page.evaluate(()=>fetch('/api/session').then(r=>r.json()));
  const products=await page.evaluate(()=>fetch('/api/products').then(r=>r.json()));
  assert.equal(products[0].quantity,3); assert.equal(products[0].stock_value_cents,800); assert.equal(products[0].average_cost_cents,267);
  const report=await page.evaluate(()=>fetch('/api/reports?period=day').then(r=>r.json()));
  assert.equal(report.total_cents,1500); assert.equal(report.total_cost_cents,800); assert.equal(report.gross_profit_cents,700); assert.equal(report.product_summary[0].units,3);
  await page.click('[data-view=reports]'); await page.click('#generate-report'); await page.waitForSelector('.report-document'); const text=await page.$eval('#report-output',e=>e.textContent); assert(text.includes('Case')); assert(text.includes('7.00')); assert(text.includes('8.00')); assert(text.includes('15.00'));
  await page.emulateMediaType('print'); assert.equal(await page.$eval('.sidebar',e=>getComputedStyle(e).display),'none');
  assert.deepEqual(errors,[]); console.log('PASS: opening cost, offline weighted restock/sale, restart, sync and printable gross-profit report');
 } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exit(1)});
