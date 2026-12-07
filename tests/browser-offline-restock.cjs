'use strict';
// Standalone against a test server: BASE_URL=http://127.0.0.1:18765 node tests/browser-offline-restock.cjs
const puppeteer = require(process.env.PUPPETEER_MODULE || 'puppeteer-core');
const assert = require('node:assert/strict');
const base = process.env.BASE_URL || 'http://127.0.0.1:18765';
const browserPath = process.env.CHROME || '/usr/bin/chromium';
(async () => {
  const browser = await puppeteer.launch({executablePath:browserPath,headless:true,args:['--no-sandbox','--disable-setuid-sandbox']});
  const page = await browser.newPage(); page.on('dialog', d => d.accept());
  page.on('pageerror', e => console.error('PAGE ERROR:',e));
  const wait = (fn, options) => page.waitForFunction(fn, {timeout:12000,...options});
  const value = (sel, v) => page.$eval(sel,(el,v) => { el.value = v; el.dispatchEvent(new Event('input',{bubbles:true})); },v);
  const text = sel => page.$eval(sel, el => el.textContent);
  const queue = () => page.evaluate(async () => { const h = await stockroomOffline.hint(); return stockroomOffline.list(stockroomOffline.scope(h)); });
  async function adjust(delta, reason) {
    await page.click('[data-action=adjust]'); await value('#adjust-form [name=delta]',String(delta)); await value('#adjust-form [name=reason]',reason); if (delta > 0) await value('#adjust-form [name=purchase_cost]','0.50');
    await page.click('#adjust-form [type=submit]'); await wait(() => !document.querySelector('#adjust-dialog').open);
  }
  async function sale(qty) {
    await page.click('#new-sale'); await page.waitForSelector('#sale-dialog[open]');
    await page.select('.sale-product', await page.$eval('.sale-product option:nth-child(2)', e => e.value));
    await value('.sale-qty',String(qty)); await page.click('#sale-form [type=submit]'); await wait(() => !document.querySelector('#sale-dialog').open);
  }
  try {
    await page.goto(base,{waitUntil:'networkidle0'}); await page.waitForSelector('#auth:not([hidden])');
    await page.click('[data-auth=register]');
    for (const [name,v] of Object.entries({company:'Offline test',name:'Owner',email:`test${Date.now()}@example.com`,password:'test-password-123'})) await value(`#auth-form [name=${name}]`,v);
    await page.click('#auth-form [type=submit]'); await page.waitForSelector('#workspace:not([hidden])');
    await page.click('#trust-device'); await wait(() => document.querySelector('#trust-device').hidden);
    await page.evaluate(async () => { await navigator.serviceWorker.ready; });
    await wait(() => !!navigator.serviceWorker.controller);
    await page.click('[data-view=products]'); await page.click('#add-product');
    for (const [name,v] of Object.entries({name:'Widget',sku:'W-1',price:'1.00',reorder_level:'0',quantity:'2',purchase_cost:'0.40'})) await value(`#product-form [name=${name}]`,v);
    await page.click('#product-form [type=submit]'); await wait(() => document.querySelector('#products-list').textContent.includes('Widget'));
    await page.setOfflineMode(true); await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    await adjust(4,'Delivery');
    await page.click('[data-view=sales]'); await sale(3);
    let q = await queue(); assert.deepEqual(q.map(x => x.type),['restock','sale']); assert(q[0].order < q[1].order);
    await page.click('[data-view=products]'); assert.match(await text('#products-list'),/3/); // 2 + 4 - 3
    await page.reload({waitUntil:'domcontentloaded'}); await page.waitForSelector('#workspace:not([hidden])');
    q = await queue(); assert.deepEqual(q.map(x => x.type),['restock','sale']);
    await page.setOfflineMode(false); await page.click('#sync-now'); await wait(async () => (await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length === 0);
    await wait(() => document.querySelector('#products-list').textContent.includes('3'));
    // Sale cannot succeed: later restock must remain behind it, even after reconnect/retry.
    await page.setOfflineMode(true); await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    await page.click('[data-view=sales]'); await sale(20);
    await page.click('[data-view=products]'); await adjust(25,'Later delivery');
    await page.setOfflineMode(false); await page.click('#sync-now');
    await wait(async () => { const h=await stockroomOffline.hint(); const q=await stockroomOffline.list(stockroomOffline.scope(h)); return q.length === 2 && q[0].status === 'blocked'; });
    q = await queue(); assert.equal(q[0].type,'sale'); assert.equal(q[1].type,'restock'); assert.equal(q[1].status,'pending');
    await page.click('[data-view=sales]'); assert.match(await text('#queued-sales'),/Blocked/);
    await page.click('[data-discard]'); await page.click('#confirm-action');
    await wait(async () => (await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length === 0);
    await wait(() => document.querySelector('#products-list').textContent.includes('28'));
    // A server-committed response lost in transit must never be added twice to the estimate.
    await page.setOfflineMode(true); await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    await page.click('[data-view=products]'); await adjust(5,'Response loss');
    await page.evaluate(() => {
      const original = window.fetch;
      window.fetch = async (...args) => {
        const response = await original(...args);
        if (window.dropAdjustment && String(args[0]).includes('/adjust') && args[1]?.method === 'POST') {
          window.dropAdjustment = false; throw new Error('Simulated lost response after commit');
        }
        return response;
      };
      window.dropAdjustment = true;
    });
    await page.setOfflineMode(false); await page.click('#sync-now');
    await wait(async () => { const h=await stockroomOffline.hint(); const q=await stockroomOffline.list(stockroomOffline.scope(h)); return q.length === 1 && q[0].attempted; });
    await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    assert.match(await text('#products-list'),/Unknown/);
    // Server received the first request; retry uses the same UUID.
    await page.click('#sync-now');
    await wait(async () => (await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length === 0);
    await wait(() => document.querySelector('#products-list').textContent.includes('33'));
    const serverProducts = await page.evaluate(async () => (await fetch('/api/products')).json()); assert.equal(serverProducts[0].quantity,33);

    // Staff can sell but cannot initiate offline restocks.
    const staffEmail = `staff${Date.now()}@example.com`;
    const created = await page.evaluate(async email => { const session=await (await fetch('/api/session')).json(); return (await fetch('/api/users',{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf_token},body:JSON.stringify({name:'Staff',email,password:'staff-password-123',role:'staff'})})).status; },staffEmail); assert.equal(created,201);
    await page.setOfflineMode(true); await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    await page.click('[data-view=products]'); await adjust(2,'Owner only');
    const ownerScope = await page.evaluate(async () => stockroomOffline.scope(await stockroomOffline.hint()));
    await page.click('#logout'); await page.waitForSelector('#auth:not([hidden])');
    await page.setOfflineMode(false);
    await value('#auth-form [name=email]',staffEmail); await value('#auth-form [name=password]','staff-password-123'); await page.click('#auth-form [type=submit]'); await page.waitForSelector('#workspace:not([hidden])');
    await page.click('#trust-device'); await wait(() => document.querySelector('#trust-device').hidden);
    assert.equal((await page.evaluate(scope => stockroomOffline.list(scope), ownerScope)).length,1);
    assert.equal((await queue()).length,0);
    assert.equal((await page.evaluate(async () => (await (await fetch('/api/products')).json())[0].quantity)),33);
    await page.setOfflineMode(true); await wait(() => document.querySelector('#sync-status').textContent.includes('Offline'));
    await page.click('[data-view=products]'); assert.equal(await page.$$eval('[data-action=adjust]', els => els.length),0);

    // Upgrade a real v1 IndexedDB with legacy untyped sales.
    const context = await browser.createBrowserContext(); const legacyPage = await context.newPage();
    await legacyPage.goto(base + '/offline.js');
    await legacyPage.evaluate(async () => {
      await new Promise((resolve,reject) => {
        const req = indexedDB.open('stockroom-offline',1);
        req.onupgradeneeded = () => { const db=req.result; db.createObjectStore('meta'); db.createObjectStore('catalog'); db.createObjectStore('draft'); const q=db.createObjectStore('queue',{keyPath:['scope','id']}); q.createIndex('scope','scope'); q.put({scope:'1:1',id:'b',at:2,status:'pending',body:{items:[]}}); q.put({scope:'1:1',id:'a',at:1,status:'pending',body:{items:[]}}); };
        req.onsuccess=() => {req.result.close(); resolve();}; req.onerror=() => reject(req.error);
      });
    });
    await legacyPage.goto(base); await legacyPage.waitForSelector('#auth:not([hidden])');
    const legacy = await legacyPage.evaluate(() => stockroomOffline.list('1:1'));
    assert.deepEqual(legacy.map(e => e.id),['a','b']); assert.deepEqual(legacy.map(e => e.order),[1,2]); assert.equal(legacy[0].type,undefined);
    await context.close();
    console.log('PASS: offline durable restock/sale, reload, FIFO, blocked stop/discard, lost response idempotency, identity isolation, staff restriction, legacy migration');
  } finally { await browser.close(); }
})().catch(err => { console.error(err); process.exitCode = 1; });
