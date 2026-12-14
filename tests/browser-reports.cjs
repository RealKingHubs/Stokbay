'use strict';
// Against a disposable running server. Set BASE_URL, CHROME and PUPPETEER_MODULE if needed.
const puppeteer = require(process.env.PUPPETEER_MODULE || 'puppeteer-core');
const assert = require('node:assert/strict');
const base = process.env.BASE_URL || 'http://127.0.0.1:18765';
(async () => {
  const browser = await puppeteer.launch({executablePath:process.env.CHROME || '/usr/bin/chromium',headless:true,args:['--no-sandbox']});
  const page = await browser.newPage();
  const errors = [];
  page.on("dialog", dialog => void dialog.accept());
  page.on('pageerror', error => errors.push(error.stack));
  const trace = message => { if(process.env.BROWSER_TRACE) console.log(message); };
  if(process.env.BROWSER_TRACE) page.on('response',response=>{ if(response.url().includes('/api/')) trace(`${response.status()} ${new URL(response.url()).pathname}`); });
  const wait = (fn, ...args) => page.waitForFunction(fn,{timeout:10000},...args);
  const value = (sel,v) => page.$eval(sel,(el,v) => {el.value=v;el.dispatchEvent(new Event('input',{bubbles:true}));},v);
  const text = sel => page.$eval(sel,el => el.textContent.trim());
  const visible = sel => page.waitForSelector(sel,{visible:true,timeout:10000});
  const queue = () => page.evaluate(async () => stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint())));
  async function navigate(view) {
    await page.click(`[data-view=${view}]`); await visible(`#view-${view}`);
  }
  async function generate() {
    await wait(() => !document.querySelector('#generate-report').disabled);
    await page.click('#generate-report'); await visible('.report-document');
    await wait(() => !document.querySelector('#print-report').disabled);
  }
  try {
    console.log('Checking report views');
    await page.setViewport({width:1440,height:960});
    await page.goto(`${base}/#register`); await visible('#auth-form'); trace('Auth visible');
    for (const [name,data] of Object.entries({company:`Report Test ${Date.now()}`,name:'Owner',email:`reports${Date.now()}@example.com`,password:'test-password-123'})) await value(`#auth-form [name=${name}]`,data);
    await page.click('#auth-form [type=submit]'); await visible('#workspace'); trace('Workspace visible');
    await visible('#trust-device'); await page.click('#trust-device'); trace('Clicked enable offline');
    await wait(() => document.querySelector('#trust-device').hidden && !!navigator.serviceWorker.controller); trace('Offline access ready');
    await navigate('reports'); trace('Report view visible'); await generate(); trace('Report generated');
    assert.match(await text('.report-document'), /No|0\.00/);
    assert.match(await text('.rpt-dates'), /Africa\/Lagos/);
    assert.doesNotMatch(await text('.rpt-dates'), /\dT\d/);
    await page.select('#report-type','top-sellers'); await generate();
    assert.equal((await text('.rpt-body')).match(/No sales in this period\./g)?.length, 1);
    await page.select('#report-type','low-stock');
    assert.equal(await page.$eval('#report-period-field',e=>e.hidden),true);
    await generate();
    assert.match(await text('.rpt-header'), /Stock as of/);
    assert.doesNotMatch(await text('.rpt-header'), /Through/);
    console.log('Checking offline edits');
    await page.setViewport({width:390,height:844});
    await navigate('products');
    await page.click('#add-product');
    for (const [name,data] of Object.entries({name:'Paper <Ink> & Co',sku:'TEST-1',price:'1.00',quantity:'2',purchase_cost:'0.40',reorder_level:'5'})) await value(`#product-form [name=${name}]`,data);
    await page.click('#product-form [type=submit]');
    await wait(() => document.querySelector('#products-list').textContent.includes('Paper <Ink> & Co'));
    await page.setOfflineMode(true);
    await wait(() => document.querySelector('#sync-status').textContent.startsWith('Offline'));
    await page.click('[data-action=adjust]');
    for (const [name,data] of Object.entries({delta:'4',reason:'Test restock',purchase_cost:'0.40'})) await value(`#adjust-form [name=${name}]`,data);
    await page.click('#adjust-form [type=submit]'); await wait(() => !document.querySelector('#adjust-dialog').open);
    await navigate('sales'); await page.click('#new-sale'); await visible('#sale-dialog[open]');
    await page.select('.sale-product', await page.$eval('.sale-product option:nth-child(2)',e=>e.value));
    await value('.sale-qty','3'); await page.click('#sale-form [type=submit]'); await visible('#sale-review-pane');
    await page.click('#sale-confirm-check'); await page.click('#confirm-sale'); await wait(() => !document.querySelector('#sale-dialog').open);
    assert.deepEqual((await queue()).map(entry=>entry.type), ['restock','sale']);
    // Reload still offline: both entries and the online-only report state survive appropriately.
    await navigate('reports'); assert.equal(await page.$eval('#generate-report',e=>e.disabled),true);
    await page.reload({waitUntil:'domcontentloaded'}); await visible('#workspace');
    assert.deepEqual((await queue()).map(entry=>entry.type), ['restock','sale']);
    assert.equal(await page.$('.report-document'),null);
    await page.setOfflineMode(false); await page.click('#sync-now');
    await wait(async () => (await stockroomOffline.list(stockroomOffline.scope(await stockroomOffline.hint()))).length === 0 && !device.syncing);
    console.log('Checking confirmed totals and layout');
    await navigate('reports'); trace('Report view visible'); await generate(); trace('Report generated');
    assert.match(await text('.rpt-lead-stats'), /Net sales3\.00/);
    assert.match(await text('.rpt-lead-stats'), /Gross profit1\.80/);
    assert.match(await text('.rpt-body'), /Units in stock3/);
    await page.select('#report-type','products'); await generate();
    assert.match(await text('.rpt-product'), /Paper <Ink> & Co/);
    assert.deepEqual(await page.$$eval('.rpt-table tfoot td > span:last-child', nodes => nodes.map(node=>node.textContent)), ['Total','3','3.00','0.00','1.20','1.80']);
    for (const [w,h] of [[1440,960],[1024,768],[768,1024],[390,844],[320,700]]) {
      await page.setViewport({width:w,height:h});
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),`page overflow at ${w}`);
      assert(await page.evaluate(() => document.querySelector('.rpt-table-box').scrollWidth <= document.querySelector('.rpt-table-box').clientWidth + 1),`report overflow at ${w}`);
      if(w<=390) assert.equal(await page.$eval('.rpt-table-wide',e=>getComputedStyle(e).display),'block');
    }
    await page.emulateMediaFeatures([{name:'prefers-color-scheme',value:'dark'}]);
    await wait(() => document.documentElement.dataset.effectiveTheme === 'dark');
    assert.equal(await page.$eval('.report-document',e=>getComputedStyle(e).backgroundColor),'rgb(17, 28, 45)');
    await page.emulateMediaType('print');
    assert.equal(await page.$eval('.rpt-table-wide',e=>getComputedStyle(e).display),'table');
    assert.equal(await page.$eval('.report-controls',e=>getComputedStyle(e).display),'none');
    assert.equal(await page.$eval('.sidebar',e=>getComputedStyle(e).display),'none');
    if(process.env.REPORT_PDF) await page.pdf({path:process.env.REPORT_PDF,format:'A4'});
    await page.emulateMediaType('screen');
    await page.evaluate(() => { window.printCalls=0; window.print=()=>{window.printCalls++;}; });
    await page.click('#print-report'); await wait(() => window.printCalls===1);
    // If the view changes before the request finishes, the old report must not reappear.
    await page.evaluate(() => {
      const fetchOriginal = window.fetch;
      window.fetch = async (...args) => {
        const response = await fetchOriginal(...args);
        if (String(args[0]).startsWith('/api/reports?')) await new Promise(resolve => { window.releaseReport = resolve; });
        return response;
      };
    });
    await page.click('#generate-report'); await wait(() => typeof window.releaseReport === 'function');
    await page.select('#report-period','month');
    await page.evaluate(() => window.releaseReport());
    assert.equal(await page.$('.report-document'),null);
    assert.equal(await page.$eval('#print-report',e=>e.disabled),true);
    for (const view of ['overview','products','sales','team']) {
      await navigate(view);
      const width = await page.evaluate(() => document.documentElement.scrollWidth);
      assert(width <= 320,`workspace overflow in ${view}: ${width}px for a 320px screen`);
    }
    assert.deepEqual(errors,[]);
    console.log('PASS: reports, print, responsive widths 320–1440, stale request, durable offline restock/sale and confirmed totals');
  } catch (error) {
    console.error('Last page:', page.url(), 'Errors:', errors);
    throw error;
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
