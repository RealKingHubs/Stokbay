'use strict';

// Only user/company identifiers and display fields are saved as an offline hint.
// Credentials, session cookies, and CSRF tokens never enter IndexedDB.
window.stockroomOffline = (() => {
  const name = 'stockroom-offline';
  let opening;
  function open() {
    if (!opening) opening = new Promise((resolve, reject) => {
      const request = indexedDB.open(name, 2);
      request.onupgradeneeded = event => {
        const db = request.result, tx = request.transaction;
        if (event.oldVersion < 1) {
          db.createObjectStore('meta'); db.createObjectStore('catalog'); db.createObjectStore('draft');
          db.createObjectStore('queue', {keyPath:['scope','id']}).createIndex('scope','scope');
        }
        // Legacy entries have timestamps but no sequence/type. Preserve their old
        // deterministic order, then assign every future append an atomic sequence.
        const queue = tx.objectStore('queue'), req = queue.getAll();
        req.onsuccess = () => {
          const entries = req.result.sort((a,b) => (a.order || 0) - (b.order || 0) || a.at - b.at || a.id.localeCompare(b.id));
          entries.forEach((entry,i) => queue.put({...entry, order:i + 1}));
          tx.objectStore('meta').put(entries.length,'sequence');
        };
      };
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(new Error('Close other Stockroom tabs and reload to enable storage.'));
      request.onsuccess = () => {
        const db = request.result;
        db.onversionchange = () => { db.close(); opening = null; };
        resolve(db);
      };
    }).catch(error => { opening = null; throw error; });
    return opening;
  }
  async function transact(stores, write, work) {
    const db = await open();
    let tx;
    if (write) {
      try { tx = db.transaction(stores, 'readwrite', {durability: 'strict'}); }
      catch { tx = db.transaction(stores, 'readwrite'); }
    } else tx = db.transaction(stores, 'readonly');
    return new Promise((resolve, reject) => {
      let value, failure;
      tx.oncomplete = () => resolve(value);
      tx.onabort = () => reject(failure || tx.error || new Error('Device storage transaction failed.'));
      const abort = error => { failure = error; tx.abort(); };
      const result = v => { value = v; };
      try { work(tx, result, abort); } catch (error) { abort(error); }
    });
  }
  const get = (store, key) => transact([store], false, (tx, result) => {
    const req = tx.objectStore(store).get(key); req.onsuccess = () => result(req.result);
  });
  const scope = user => `${user.company_id}:${user.id}`;
  function trust(user) {
    const hint = {id:user.id, company_id:user.company_id, name:user.name, company_name:user.company_name, role:user.role};
    return transact(['meta','catalog'], true, tx => {
      const meta = tx.objectStore('meta');
      const req = meta.get('trusted');
      req.onsuccess = () => {
        if (req.result && scope(req.result) !== scope(hint)) tx.objectStore('catalog').delete(scope(req.result));
        meta.put(hint,'trusted');
      };
    });
  }
  function forget(expected) {
    return transact(['meta','catalog'], true, tx => {
      const meta = tx.objectStore('meta');
      const req = meta.get('trusted');
      req.onsuccess = () => {
        if (req.result && (!expected || scope(req.result) === expected)) {
          tx.objectStore('catalog').delete(scope(req.result)); meta.delete('trusted');
        }
      };
    });
  }
  function cacheProducts(account, products, expectedRevision) {
    return transact(['meta','catalog'], true, (tx, result) => {
      const meta = tx.objectStore('meta'), rev = meta.get('revision:' + account);
      rev.onsuccess = () => {
        if ((rev.result || 0) !== expectedRevision) return result(false);
        const req = meta.get('trusted');
        req.onsuccess = () => {
          const snapshot = {products, at:Date.now(), uncertain:[]};
          if (req.result && scope(req.result) === account) tx.objectStore('catalog').put(snapshot, account);
          result(snapshot);
        };
      };
    });
  }
  const draftConflict = () => new Error('The draft changed in another tab. Close and reopen the sale to load the saved version.');
  function writeDraft(account, expected, cart, entry) {
    return transact(entry ? ['draft','queue','meta'] : ['draft'], true, (tx, result, abort) => {
      const drafts = tx.objectStore('draft');
      const req = drafts.get(account);
      req.onsuccess = () => {
        const version = req.result?.version || 0;
        if (version !== expected) return abort(draftConflict());
        const next = version + 1;
        // Keep a revision tombstone so a stale tab cannot enqueue the same draft.
        drafts.put({version:next, cart}, account);
        if (entry) appendInTx(tx, account, entry);
        result(next);
      };
    });
  }
  function appendInTx(tx, account, entry) {
    const meta = tx.objectStore('meta'), req = meta.get('sequence');
    req.onsuccess = () => { const order = (req.result || 0) + 1; meta.put(order,'sequence'); tx.objectStore('queue').add({...entry, scope:account, order}); };
  }
  function append(account, entry) {
    return transact(['meta','queue'], true, tx => appendInTx(tx,account,entry));
  }
  const revision = async account => (await get('meta','revision:' + account)) || 0;
  function touch(tx, account) {
    const meta = tx.objectStore('meta'), key = 'revision:' + account, req = meta.get(key);
    req.onsuccess = () => meta.put((req.result || 0) + 1,key);
  }
  function attempted(account,id) {
    return transact(['queue','meta'], true, (tx,result) => {
      const q = tx.objectStore('queue'), req = q.get([account,id]);
      req.onsuccess = () => { if (!req.result || req.result.status === 'blocked') return result(false);
        q.put({...req.result, attempted:true}); touch(tx,account); result(true); };
    });
  }
  function list(account) {
    return transact(['queue'], false, (tx, result) => {
      const req = tx.objectStore('queue').index('scope').getAll(account);
      req.onsuccess = () => result(req.result.sort((a,b) => (a.order || 0) - (b.order || 0) || a.at - b.at || a.id.localeCompare(b.id)));
    });
  }
  function settle(account, id, action, reason) {
    return transact(['queue','catalog','meta'], true, (tx, result) => {
      const queue = tx.objectStore('queue');
      const req = queue.get([account,id]);
      req.onsuccess = () => {
        const entry = req.result;
        if (!entry || (action === 'discard' && entry.status !== 'blocked')) return result(false);
        if (action === 'block') queue.put({...entry, status:'blocked', reason});
        else {
          // An attempted request may have committed even if its response was lost.
          // Mark affected snapshot quantities unknown until a fresh server read.
          if (entry.attempted) {
            const catalog = tx.objectStore('catalog'), snap = catalog.get(account);
            snap.onsuccess = () => { if (snap.result) {
              const ids = entry.type === 'restock' ? [entry.product_id] : (entry.body.items || []).map(i => i.product_id);
              catalog.put({...snap.result, uncertain:[...new Set([...(snap.result.uncertain || []), ...ids.map(String)])]},account);
            }};
          }
          queue.delete([account,id]);
        }
        touch(tx,account);
        result(true);
      };
    });
  }
  function uuid() {
    if (crypto.randomUUID) return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, byte => byte.toString(16).padStart(2,'0')).join('');
    return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
  }
  return {open,scope,trust,forget,cacheProducts,hint:() => get('meta','trusted'),catalog:account => get('catalog',account),draft:account => get('draft',account),entry:(account,id) => get('queue',[account,id]),writeDraft,append,revision,attempted,list,settle,uuid};
})();
