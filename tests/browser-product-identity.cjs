'use strict';
// Isolated end-to-end server + browser: set CHROME and PUPPETEER_MODULE when needed.
const puppeteer = require(process.env.PUPPETEER_MODULE || 'puppeteer-core');
const assert = require('node:assert/strict');
const {spawn,spawnSync} = require('node:child_process');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const {randomUUID,createHash} = require('node:crypto');
const dir = fs.mkdtempSync(path.join(os.tmpdir(),'stockroom-identity-'));
const dbPath = path.join(dir,'test.sqlite');
const port = 19000 + Math.floor(Math.random()*10000), base = `http://127.0.0.1:${port}`;
const server = spawn('python3',['app.py'],{cwd:process.cwd(),env:{...process.env,PORT:String(port),INVENTORY_DB:dbPath},stdio:'ignore'});
(async () => {
 let browser;
 try {
  for (let i=0;i<100;i++) { try {if ((await fetch(base)).ok) break;} catch {} await new Promise(r=>setTimeout(r,100)); }
  browser = await puppeteer.launch({executablePath:process.env.CHROME || '/usr/bin/chromium',headless:true,args:['--no-sandbox']});
  const a = await browser.newPage(), c = await browser.createBrowserContext(), b = await c.newPage();
  for (const p of [a,b]) {p.on('dialog',d=>d.accept()); p.on('pageerror',e=>console.error('PAGE ERROR',e));}
  const wait = (p,f) => p.waitForFunction(f,{timeout:15000});
  const value = (p,sel,v) => p.$eval(sel,(el,v)=>{el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));},v);
  const queue = p => p.evaluate(async()=>stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint())));
  const post = (p,url,method,body) => p.evaluate(async ({url,method,body})=>{const s=await fetch('/api/session').then(r=>r.json()); const r=await fetch(url,{method,headers:{'Content-Type':'application/json','X-CSRF-Token':s.csrf_token},...(body ? {body:JSON.stringify(body)} : {})}); return {status:r.status,data:await r.json()};},{url,method,body});
  const create = p => post(p,'/api/products','POST',{name:'Original',sku:'OLD',category:'',price_cents:100,quantity:5,reorder_level:0});
  const addEntry = (p,entry) => p.evaluate(async entry=>stockroomOffline.append(stockroomOffline.scope(await stockroomOffline.hint()),entry),entry);
  const discard = async p=>{await p.click('[data-view=sales]');await p.click('[data-discard]');await p.click('#confirm-action');};
  await a.goto(base); await a.waitForSelector('#auth:not([hidden])'); await a.click('[data-auth=register]');
  const email=`identity${Date.now()}@example.com`, password='test-password-123';
  for (const [k,v] of Object.entries({company:'Identity',name:'Owner',email,password})) await value(a,`#auth-form [name=${k}]`,v);
  await a.click('#auth-form [type=submit]'); await a.waitForSelector('#workspace:not([hidden])');
  await a.click('#trust-device'); await wait(a,()=>document.querySelector('#trust-device').hidden); await a.evaluate(()=>navigator.serviceWorker.ready); await wait(a,()=>!!navigator.serviceWorker.controller);
  const made=await create(a); assert.equal(made.status,201); const original=made.data;
  await a.click('#sync-now'); await wait(a,()=>document.querySelector('#products-list').textContent.includes('Original'));
  await b.goto(base); await b.waitForSelector('#auth:not([hidden])'); await value(b,'#auth-form [name=email]',email); await value(b,'#auth-form [name=password]',password); await b.click('#auth-form [type=submit]'); await b.waitForSelector('#workspace:not([hidden])');
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline'));
  await a.click('[data-view=products]'); await a.click('[data-action=adjust]');
  for (const [k,v] of Object.entries({delta:'2',reason:'Delivery',purchase_cost:'0.50'})) await value(a,`#adjust-form [name=${k}]`,v);
  await a.click('#adjust-form [type=submit]'); await wait(a,()=>!document.querySelector('#adjust-dialog').open);
  await a.click('[data-view=sales]'); await a.click('#new-sale'); await a.waitForSelector('#sale-dialog[open]'); await a.select('.sale-product',String(original.id)); await value(a,'.sale-qty','1'); await a.click('#sale-form [type=submit]'); await wait(a,()=>!document.querySelector('#sale-dialog').open);
  let q=await queue(a); assert.equal(q.length,2); assert.equal(q[0].body.product_token,original.product_token); assert.equal(q[1].body.items[0].product_token,original.product_token);
  // A saved draft also retains the selected immutable identity.
  await a.click('#new-sale'); await a.waitForSelector('#sale-dialog[open]'); await a.select('.sale-product',String(original.id)); await value(a,'#sale-form [name=note]','Saved original draft'); await wait(a,()=>document.querySelector('#draft-status').textContent.includes('Draft saved'));
  assert.equal((await post(b,`/api/products/${original.id}`,'DELETE')).status,200);
  const replacement=await post(b,'/api/products','POST',{name:'Replacement',sku:'NEW',category:'',price_cents:200,quantity:9,reorder_level:0});
  assert.equal(replacement.status,201); assert.equal(replacement.data.id,original.id); assert.notEqual(replacement.data.product_token,original.product_token);
  await a.setOfflineMode(false); await a.evaluate(()=>checkConnection({reload:true}));
  await wait(a,async()=>{const q=await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()));return q.length===2&&q[0].status==='blocked';});
  await wait(a,()=>document.querySelector('#queued-sales').textContent.includes('Product changed'));
  let rendered=await a.$eval('#queued-sales',e=>e.textContent); assert(rendered.includes('Original')); assert(!rendered.includes('Replacement'));
  assert.equal(await a.$eval('.sale-product',e=>e.value),''); assert.match(await a.$eval('.sale-product',e=>e.textContent),/Replacement/); assert.match(await a.$eval('#draft-status',e=>e.textContent),/choose changed or missing products again/); await value(a,'#sale-form [name=note]','Do not overwrite'); const preserved=await a.evaluate(async()=>stockroomOffline.draft(stockroomOffline.scope(await stockroomOffline.hint()))); assert.equal(preserved.cart.note,'Saved original draft'); assert.equal(preserved.cart.lines[0].product_token,original.product_token); await a.$eval('#sale-dialog',d=>d.close());
  await discard(a); await wait(a,async()=>{const q=await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()));return q.length===1&&q[0].status==='blocked';});
  q=await queue(a); assert.equal(q[0].body.items[0].product_token,original.product_token); await discard(a); await wait(a,async()=>(await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length===0);
  assert.equal((await b.evaluate(()=>fetch('/api/products').then(r=>r.json())))[0].quantity,9);
  // First-time legacy records are sent unchanged and blocked, not upgraded.
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline'));
  const legacyId=randomUUID(), legacyBody={delta:1,reason:'Old pending',purchase_cost_cents:50,client_adjustment_id:legacyId};
  await addEntry(a,{id:legacyId,type:'restock',product_id:original.id,at:Date.now(),status:'pending',body:legacyBody});
  await a.setOfflineMode(false); await a.click('#sync-now'); await wait(a,async()=>{const q=await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()));return q.length===1&&q[0].status==='blocked';});
  q=await queue(a); assert.deepEqual(q[0].body,legacyBody); await discard(a); await wait(a,async()=>(await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length===0);
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline'));
  const legacySaleId=randomUUID(), legacySaleBody={items:[{product_id:original.id,quantity:1}],note:'Old sale',client_sale_id:legacySaleId};
  await addEntry(a,{id:legacySaleId,type:'sale',at:Date.now(),status:'pending',body:legacySaleBody});
  await a.setOfflineMode(false); await a.click('#sync-now'); await wait(a,async()=>{const q=await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()));return q.length===1&&q[0].status==='blocked';});
  q=await queue(a); assert.deepEqual(q[0].body,legacySaleBody); await discard(a); await wait(a,async()=>(await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length===0);
  // Seed an already-committed legacy replay record, as a pre-upgrade server would have done.
  const replayId=randomUUID(), replayBody={delta:1,reason:'Already committed',purchase_cost_cents:50,client_adjustment_id:replayId};
  const session=await a.evaluate(()=>fetch('/api/session').then(r=>r.json()));
  const hash=createHash('sha256').update(JSON.stringify([original.id,1,'Already committed',50])).digest('hex');
  const seed=spawnSync('python3',['-c',`import sqlite3,sys\nc=sqlite3.connect(sys.argv[1]);c.execute('INSERT INTO adjustment_replays(company_id,user_id,client_adjustment_id,request_hash,product_id,quantity_after) VALUES(?,?,?,?,?,?)',(int(sys.argv[2]),int(sys.argv[3]),sys.argv[4],sys.argv[5],int(sys.argv[6]),9));c.commit()`,dbPath,String(session.user.company_id),String(session.user.id),replayId,hash,String(original.id)]); assert.equal(seed.status,0,seed.stderr.toString());
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline')); await addEntry(a,{id:replayId,type:'restock',product_id:original.id,at:Date.now(),status:'pending',attempted:true,body:replayBody});
  await a.setOfflineMode(false); await a.click('#sync-now'); await wait(a,async()=>(await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length===0); assert.equal((await b.evaluate(()=>fetch('/api/products').then(r=>r.json())))[0].quantity,9);
  const saleReplayId=randomUUID(), saleReplayBody={items:[{product_id:original.id,quantity:1}],note:'Already sold',client_sale_id:saleReplayId};
  const saleHash=createHash('sha256').update(JSON.stringify([[[original.id,1]],'Already sold'])).digest('hex');
  const seedSale=spawnSync('python3',['-c',`import sqlite3,sys
c=sqlite3.connect(sys.argv[1]);cid=int(sys.argv[2]);uid=int(sys.argv[3]);cur=c.execute("INSERT INTO sales(company_id,total_cents,created_by,note) VALUES(?,200,'Owner','Already sold')",(cid,));c.execute('INSERT INTO sale_replays(company_id,user_id,client_sale_id,request_hash,sale_id) VALUES(?,?,?,?,?)',(cid,uid,sys.argv[4],sys.argv[5],cur.lastrowid));c.commit()`,dbPath,String(session.user.company_id),String(session.user.id),saleReplayId,saleHash]); assert.equal(seedSale.status,0,seedSale.stderr.toString());
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline')); await addEntry(a,{id:saleReplayId,type:'sale',at:Date.now(),status:'pending',attempted:true,body:saleReplayBody});
  await a.setOfflineMode(false); await a.click('#sync-now'); await wait(a,async()=>(await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length===0); assert.equal((await b.evaluate(()=>fetch('/api/products').then(r=>r.json())))[0].quantity,9);
  // Wait for post-replay catalog refresh before simulating an old cached catalog.
  await a.evaluate(async()=>{if (syncing) await syncing;});
  // Old cached catalog and draft: edits cannot replace old selections offline.
  await a.evaluate(async()=>{const h=await stockroomOffline.hint(),scope=stockroomOffline.scope(h), snap=await stockroomOffline.catalog(scope),rev=await stockroomOffline.revision(scope); snap.products.forEach(p=>delete p.product_token); await stockroomOffline.cacheProducts(scope,snap.products,rev); const d=await stockroomOffline.draft(scope); await stockroomOffline.writeDraft(scope,d?.version||0,null);});
  await a.setOfflineMode(true); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Offline')); await a.reload(); await a.waitForSelector('#workspace:not([hidden])');
  await a.click('[data-view=products]'); await a.click('[data-action=adjust]'); for (const [k,v] of Object.entries({delta:'1',reason:'Old cache',purchase_cost:'1.00'})) await value(a,`#adjust-form [name=${k}]`,v);
  await a.click('#adjust-form [type=submit]'); await wait(a,()=>document.querySelector('#adjust-form .form-error').textContent.includes('Connect to the internet')); assert.match(await a.$eval('#adjust-form .form-error',e=>e.textContent),/Connect to the internet/); assert.equal((await queue(a)).length,0); await a.$eval('#adjust-dialog',d=>d.close());
  await a.click('[data-view=sales]'); await a.click('#new-sale'); await a.waitForSelector('#sale-dialog[open]');
  await a.select('.sale-product',String(original.id)); assert.equal(await a.$eval('.sale-product',e=>e.value),''); assert.match(await a.$eval('#draft-status',e=>e.textContent),/Connect to the internet/); assert.equal((await queue(a)).length,0); await a.$eval('#sale-dialog',d=>d.close());
  await a.evaluate(async id=>{const scope=stockroomOffline.scope(await stockroomOffline.hint()),d=await stockroomOffline.draft(scope); await stockroomOffline.writeDraft(scope,d?.version||0,{lines:[{product:String(id),quantity:'1'}],note:'legacy'});},original.id);
  await a.click('#new-sale'); await a.waitForSelector('#sale-dialog[open]'); assert.equal(await a.$eval('.sale-product',e=>e.value),'');
  await value(a,'#sale-form [name=note]','changed'); await a.select('.sale-product',String(original.id)); assert.equal(await a.$eval('.sale-product',e=>e.value),'');
  let draft=await a.evaluate(async()=>stockroomOffline.draft(stockroomOffline.scope(await stockroomOffline.hint()))); assert.equal(draft.cart.note,'legacy'); assert.equal(draft.cart.lines[0].product_token,undefined);
  await a.setOfflineMode(false); await a.click('#sync-now'); await wait(a,()=>document.querySelector('#sync-status').textContent.includes('Online')); await wait(a,()=>device.verifiedCatalog && document.querySelector('#products-list').textContent.includes('Replacement'));
  await a.select('.sale-product',String(original.id)); await wait(a,()=>document.querySelector('#draft-status').textContent.includes('Draft saved')); draft=await a.evaluate(async()=>stockroomOffline.draft(stockroomOffline.scope(await stockroomOffline.hint()))); assert.equal(draft.cart.lines[0].product_token,replacement.data.product_token);
  console.log('PASS: reused ID blocks old restock and sale, snapshots, unchanged legacy block/replay, missing cache token and legacy draft reselection');
 } finally {if(browser) await browser.close(); server.kill(); fs.rmSync(dir,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
