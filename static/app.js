'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const state = { session: null, products: [], movements: [], sales: [], users: [], workspaces: [], subscription: null, paymentMethod: null, subscriptionRequired: true, planOptions: [], billingPeriod: 'monthly', errors: {}, view: 'overview' };
const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const money = cents => { const n = Number(cents ?? 0); if (!Number.isSafeInteger(n)) return 'Amount exceeds display limit'; const abs = Math.abs(n); return `${n < 0 ? '-' : ''}${Math.floor(abs / 100).toLocaleString()}.${String(abs % 100).padStart(2,'0')}`; };
const costMoney = value => value == null || value === '' || !Number.isFinite(Number(value)) ? 'Unknown' : money(value);
const profitMoney = value => value == null || value === '' || !Number.isFinite(Number(value)) ? 'Unknown' : Number(value) < 0 ? `<span class="negative-profit">${money(value)} (loss)</span>` : money(value);
const number = n => Number(n || 0).toLocaleString();
const date = value => { if (!value) return '—'; const d = new Date(String(value).replace(' ', 'T') + (String(value).includes('T') || /Z|[+-]\d\d:\d\d$/.test(value) ? '' : 'Z')); return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString(undefined, {dateStyle:'medium',timeStyle:'short'}); };
const compactDate = value => { if (!value) return '-'; const d = new Date(String(value).replace(' ', 'T') + (String(value).includes('T') || /Z|[+-]\d\d:\d\d$/.test(value) ? '' : 'Z')); return Number.isNaN(d.getTime()) ? String(value) : d.toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}); };
const cap = s => String(s || '').replace(/^./, c => c.toUpperCase());
const canManage = () => device.online && ['owner','manager'].includes(state.session?.user.role);
const canRestock = () => ['owner','manager'].includes(state.session?.user.role) && device.storage && (device.online || device.trusted);
const canSell = () => ['owner','manager','staff'].includes(state.session?.user.role);
const canSeeFinancials = () => ['owner','manager'].includes(state.session?.user.role);
const isOwner = () => device.online && state.session?.user.role === 'owner';
const canManageBilling = () => device.online && state.session?.user.account_role==='owner' && !state.session?.user.billing_exempt;
const canReport = () => ['owner','manager'].includes(state.session?.user.role);
const expensesOn = () => Boolean(state.session?.user.expenses_enabled);
let reportGeneration = 0, reportData = null, reportBusy = '', businessToDelete = null;
let toastTimer, lastQueueMarkup, publicPricingOptions = [], publicPricingPeriod = 'monthly';
function notify(message) { if (window.StocbayUI) { window.StocbayUI.toast(message); return; } const node = $('#toast'); node.textContent = message; node.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { node.hidden = true; }, 4500); }
function formError(form, message = '') { const el = $('.form-error', form); if (el) { el.textContent = message; el.hidden = !message; } }
function addPasswordVisibilityToggles(){
  $$('input[type="password"]').forEach((input,index)=>{
    const wrap=document.createElement('span');wrap.className='password-input-wrap';
    if(!input.id)input.id=`password-visibility-${index+1}`;
    input.before(wrap);wrap.append(input);
    const button=document.createElement('button');button.type='button';button.className='password-visibility-toggle';button.setAttribute('aria-label','Show password');button.setAttribute('aria-controls',input.id);button.setAttribute('aria-pressed','false');button.title='Show password';
    button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M2.5 12s3.4-6 9.5-6 9.5 6 9.5 6-3.4 6-9.5 6-9.5-6-9.5-6Z"/><circle cx="12" cy="12" r="2.7"/><path class="password-eye-slash" d="m4 4 16 16" hidden/></svg>';
    button.addEventListener('click',()=>{const shown=input.type==='password';input.type=shown?'text':'password';button.setAttribute('aria-pressed',String(shown));button.setAttribute('aria-label',shown?'Hide password':'Show password');button.title=shown?'Hide password':'Show password';$('.password-eye-slash',button).toggleAttribute('hidden',!shown);});
    wrap.append(button);
  });
}
addPasswordVisibilityToggles();
const themeModeSelect=$('#theme-mode');
const themePreference=window.matchMedia?.('(prefers-color-scheme: dark)');
function applyThemeMode(mode,persist=true){
  if(!['system','light','dark'].includes(mode))mode='system';
  const dark=mode==='dark'||(mode==='system'&&Boolean(themePreference?.matches));
  const root=document.documentElement;root.dataset.themeMode=mode;root.dataset.effectiveTheme=dark?'dark':'light';
  const color=document.querySelector('meta[name="theme-color"]');if(color)color.content=dark?'#101820':'#f6f7f9';
  if(themeModeSelect&&themeModeSelect.value!==mode)themeModeSelect.value=mode;
  if(persist){try{localStorage.setItem('stockroom-theme-mode',mode);}catch{/* Keep this selection for the current page even if storage is unavailable. */}}
}
if(themeModeSelect){themeModeSelect.value=document.documentElement.dataset.themeMode||'system';themeModeSelect.addEventListener('change',()=>applyThemeMode(themeModeSelect.value));}
if(themePreference){const updateSystemTheme=()=>{if(document.documentElement.dataset.themeMode==='system')applyThemeMode('system',false);};if(themePreference.addEventListener)themePreference.addEventListener('change',updateSystemTheme);else themePreference.addListener(updateSystemTheme);}
const db = window.stockroomOffline;
const validProductToken = token => typeof token === 'string' && /^[0-9a-f]{32}$/i.test(token);
const sameProduct = (product, token) => Boolean(product && validProductToken(token) && product.product_token === token);
const catalogNeeded = 'Connect to the internet and update the product list before choosing this product.';
const device = {online:false, trusted:false, storage:false, shell:false, queue:[], snapshot:null, productsReady:false, epoch:0, syncing:false, detail:'', retryAt:0, uncertain:[], verifiedCatalog:false};
const accountOf = session => session?.authenticated && session.user?.id != null && session.user?.company_id != null ? `${session.user.company_id}:${session.user.id}` : null;
const context = () => ({account:accountOf(state.session), epoch:device.epoch});
const current = ctx => Boolean(ctx.account && ctx.account === accountOf(state.session) && ctx.epoch === device.epoch);
const stale = () => new Error('The signed-in workspace changed. Please try again.');
function requireCurrent(ctx) { if (!current(ctx)) throw stale(); }
async function request(path, {method = 'GET', headers = {}, body, timeout = 12000} = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  const multipart = typeof FormData !== 'undefined' && body instanceof FormData;
  try {
    return await fetch(path, {method, headers:{...(body === undefined || multipart ? {} : {'Content-Type':'application/json'}), ...headers}, credentials:'same-origin', cache:'no-store', redirect:'error', signal:controller.signal, ...(body === undefined ? {} : {body:multipart ? body : JSON.stringify(body)})});
  } catch {
    const error = new Error('Couldn’t reach Stocbay. Check your connection and try again.'); error.transport = true; throw error;
  } finally { clearTimeout(timer); }
}
async function responseData(response) { try { return await response.json(); } catch { return null; } }
function readableError(message) {
  if (message === 'Invalid reorder_level') return 'Enter a whole number for when stock should be marked as low.';
  if (message === 'Invalid quantity') return 'Enter a valid number of items.';
  if (message === 'Invalid price_cents') return 'Enter a valid selling price for each item.';
  if (message === 'Invalid purchase_cost_cents') return 'Enter a valid purchase cost for each item.';
  if (message === 'Missing or invalid product identity; reconcile this queued operation') return 'We cannot safely match this saved change to a product. Check it against the sales or stock history before removing it.';
  if (message === 'Product identity changed or product unavailable; reconcile this queued operation') return 'The product was removed or replaced. Check this saved change before removing it.';
  if (message === 'Request error') return 'The request could not be processed. Check your details and try again.';
  if (message === 'Internal server error') return 'The server encountered an error. Try again, and contact your administrator if it continues.';
  return message;
}
function httpError(response, data, path = '') {
  const message = response.status === 404 && path.includes('/import')
    ? `${readableError(data?.error) || 'Import route not found'} (${path})`
    : readableError(data?.error) || `Request failed (HTTP ${response.status}). Please try again.`;
  const error = new Error(message);
  error.status = response.status;
  return error;
}
async function onlineSession() {
  const response = await request('/api/session');
  const data = await responseData(response);
  if (response.status === 401) return {authenticated:false};
  if (!response.ok) throw httpError(response,data);
  if (data?.authenticated !== false && (!accountOf(data) || typeof data.csrf_token !== 'string' || !data.csrf_token)) throw new Error('The server did not confirm a valid session.');
  return data;
}
function syncHeaders(user) { return {'X-Sync-Company':String(user.company_id),'X-Sync-User':String(user.id)}; }
async function verified(ctx) {
  const session = await onlineSession();
  requireCurrent(ctx);
  if (accountOf(session) !== ctx.account) {
    await lockWorkspace(ctx, 'Your session changed. Sign in online as the same user and company to send saved transactions.');
    throw stale();
  }
  const roleChanged = state.session?.user.role !== session.user.role;
  if (state.session?.csrf_token !== session.csrf_token || roleChanged) clearReport();
  state.session = session;
  if (roleChanged) updateWorkspace();
  return session;
}
async function api(path, {method = 'GET', body, timeout = 12000} = {}) {
  const authRequest = path === '/api/login' || path === '/api/register';
  const ctx = context();
  let headers = {};
  if (authRequest) {
    const session = await onlineSession();
    if (accountOf(session)) headers['X-CSRF-Token'] = session.csrf_token;
  } else {
    if (!device.online) throw new Error('This action requires an online connection.');
    const session = await verified(ctx);
    headers = {...syncHeaders(session.user), 'X-CSRF-Token':session.csrf_token};
  }
  const response = await request(path,{method,headers,body,timeout});
  const data = await responseData(response);
  if (!authRequest) {
    requireCurrent(ctx);
    if (response.status === 401) await lockWorkspace(ctx, 'Your session ended. Sign in online as the same user and company to send saved transactions.');
  }
  if (!response.ok || !data) throw httpError(response,data,path);
  return data;
}
function setBusy(button, busy, label) { if (!button) return; if (busy) { button.dataset.label = button.textContent; button.textContent = label || 'Please wait…'; button.disabled = true; } else { button.textContent = button.dataset.label || button.textContent; button.disabled = false; } }
function showLanding() {
  $('#landing').hidden=false;
  $('#auth').hidden=true;
  $('#workspace').hidden=true;
  $('#loading').hidden=true;
}
function returnToLanding() {
  history.replaceState(history.state,'',location.pathname+location.search);
  showLanding();
  void loadPublicPricing();
}
async function loadPublicPricing() {
  const note=$('#public-pricing-note');
  try {
    const response=await request('/api/pricing',{timeout:10000});
    const data=await responseData(response);
    if(!response.ok||!Array.isArray(data?.options))throw new Error('Pricing unavailable');
    publicPricingOptions=data.options;
    const configured=publicPricingOptions.length===6&&publicPricingOptions.every(option=>option.available&&option.amount!=null&&option.currency);
    $('#public-billing-switch').hidden=!configured;
    for(const tier of ['basic','standard','premium']){
      const option=publicPricingOptions.find(item=>item.plan===tier&&item.interval===publicPricingPeriod);
      const price=$(`[data-public-price="${tier}"]`);
      const unit=price?.parentElement.querySelector('[data-public-unit]');
      if(option?.available&&option.amount!=null&&option.currency){
        const format=new Intl.NumberFormat(undefined,{style:'currency',currency:option.currency});
        const digits=format.resolvedOptions().maximumFractionDigits;
        price.textContent=format.format(Number(option.amount)/(10**digits));
        price.classList.remove('price-not-ready');
        if(unit){unit.hidden=false;unit.textContent=publicPricingPeriod==='annually'?'per year':'per month';}
      }else{
        price.textContent='Price not published';
        price.classList.add('price-not-ready');
        if(unit)unit.hidden=true;
      }
    }
    if(note)note.textContent=configured?'Prices are shown in the selected billing period. New accounts begin with a three-month Standard trial.':'Paid plan prices are not published yet. Start with a three-month Standard trial; no payment details are needed to create an account.';
  }catch{
    $('#public-billing-switch').hidden=true;
    for(const price of $$('[data-public-price]')){price.textContent='Price unavailable';price.classList.add('price-not-ready');}
    if(note)note.textContent='Pricing could not be loaded. New accounts begin with a three-month Standard trial.';
  }
}
function showAuth(message = '', mode = 'login') {
  clearReport();
  device.epoch++;
  Object.assign(device,{online:false,trusted:false,queue:[],snapshot:null,productsReady:false,detail:'',retryAt:0,uncertain:[],verifiedCatalog:false});
  Object.assign(state,{session:null,products:[],movements:[],sales:[],users:[],workspaces:[],subscription:null,paymentMethod:null,subscriptionRequired:true,planOptions:[],billingPeriod:'monthly',errors:{}});
  editor = null; lastQueueMarkup = undefined;
  $$('dialog[open]').forEach(d => d.close());
  for (const id of ['metrics','attention','activity','products-list','sales-list','team-list','queued-sales','sale-items']) $('#'+id).replaceChildren();
  for (const id of ['sale-form','product-form','adjust-form','set-cost-form','user-form']) $('#'+id).reset();
  for (const id of ['user-name','user-initial','user-role','menu-profile-name','menu-profile-email','menu-profile-role','company-name','company-initial','adjust-product','set-cost-product','confirm-title','confirm-message','toast','sync-status','sync-detail','draft-status','sale-total']) $('#'+id).textContent = '';
  $('#toast').hidden = true;
  $('#sale-form').inert = false;
  $('#product-search').value = '';
  $('#product-filter').value = 'all';
  $('#product-category-filter').value = 'all';
  $('#profile-menu').hidden=true;$('#profile-menu-trigger').setAttribute('aria-expanded','false');
  $('#landing').hidden = true; $('#workspace').hidden = true; $('#auth').hidden = false; $('#loading').hidden = true;
  const tab=$(`.auth-tab[data-auth="${mode==='register'?'register':'login'}"]`);if(tab&&!tab.classList.contains('active'))tab.click();
  $('#auth-status').textContent = message; $('#auth-status').hidden = !message;
}
async function lockWorkspace(ctx, message) {
  if (!current(ctx)) return;
  try { localStorage.setItem('stockroom-offline-disabled','1'); } catch { /* IDB still controls the hint */ }
  showAuth(message);
  try { await db.forget(ctx.account); } catch { $('#auth-status').textContent = `${message} Device storage could not be cleared; don’t use this browser offline on a shared device.`; }
}
function updateWorkspace() {
  if (!state.session) return;
  const u = state.session.user;
  $('#company-name').textContent = u.company_name; $('#company-initial').textContent = (u.company_name || 'C').trim().charAt(0); $('#user-name').textContent = u.name; $('#user-initial').textContent = (u.name || 'U').trim().charAt(0); $('#user-role').textContent = cap(u.role);
  const ownerOnline=device.online&&u.role==='owner';
  const accountOwner=canManageBilling();
  $('#business-nav').hidden = !ownerOnline;
  $('#business-nav-label').hidden = !ownerOnline;
  $('#billing-nav').hidden = !accountOwner;
  $('#menu-profile-name').textContent=u.name||'';$('#menu-profile-email').textContent=u.email||'';$('#menu-profile-role').textContent=cap(u.role)+' access';
  $('#manage-account-menu').hidden=!device.online;
  renderAccountPage();
  renderWorkspaces();
  $('#reports-nav').hidden = !canReport();
  $('#expenses-nav').hidden = !(canReport() && expensesOn());
  window.StocbayExpenses?.sync();
  if (!canReport()) { clearReport(); if (state.view === 'reports') navigate('overview'); }
  $('#team-nav').hidden = !isOwner(); $$('.can-manage').forEach(el => el.hidden = !canManage()); $$('.can-sell').forEach(el => el.hidden = !canSell());
  $('#csv-export').hidden = !device.online;
  $('#sales-csv-export').hidden = !device.online;
  $('#logout').textContent = device.online ? 'Sign out' : 'Lock offline access';
  $('#logout').title = device.online ? 'Sign out' : 'Lock offline access';
  $('#logout').setAttribute('aria-label',$('#logout').title);
  if (!device.online) for (const id of ['product-dialog','user-dialog']) $('#'+id).close();
  if (state.view === 'team' && !isOwner()) navigate('overview');
  if (['businesses','billing'].includes(state.view) && u.role !== 'owner') navigate('overview');
  if (state.view === 'manage-account' && !device.online) navigate('overview');
  renderAll();
}
function renderWorkspaces() {
  if (!state.session) return;
  const select=$('#workspace-switcher'), current=state.session.user.company_id;
  select.replaceChildren(...state.workspaces.map(w => {const option=document.createElement('option'); option.value=String(w.id); option.textContent=w.name; option.selected=Number(w.id)===Number(current); return option;}));
  select.hidden=state.workspaces.length<2 || !device.online;
  $('#company-text').hidden=!select.hidden;
  const list=$('#business-list');
  const ownedCount=state.workspaces.filter(w=>w.role==='owner').length;
  $('#business-count').textContent=`${ownedCount} owned`;
  if (list) list.innerHTML=state.workspaces.length ? `<div class="business-list">${state.workspaces.map(w=>`<div class="business-row-wrap"><button class="business-row ${Number(w.id)===Number(current)?'current':''}" type="button" data-switch-business="${esc(w.id)}"><span class="business-initial">${esc((w.name||'B').trim().charAt(0))}</span><span class="business-label"><strong>${esc(w.name)}</strong><small>${cap(w.role)} &middot; Separate workspace</small></span>${Number(w.id)===Number(current)?'<span class="badge">Open</span>':'<span class="business-open">Open</span>'}</button>${w.role==='owner'&&ownedCount>1?`<button class="business-delete" type="button" data-delete-business="${esc(w.id)}" data-business-name="${esc(w.name)}" aria-label="Delete ${esc(w.name)} permanently">Delete</button>`:''}</div>`).join('')}</div>` : '<div class="empty"><strong>Sign in online to load your businesses.</strong></div>';
  renderPlanOptions();
}
function renderPlanOptions() {
  const output=$('#subscription-status');
  if (!output || !state.session) return;
  const current=state.subscription || {plan:'standard',status:'active'};
  const owned=state.workspaces.filter(w=>w.role==='owner').length;
  const active=Boolean(current.billing_interval&&['active','non_renewing'].includes(current.billing_status||current.status));
  const trial=Boolean(current.trial_active);
  const currentName=trial?'Standard trial':active?({basic:'Basic',standard:'Standard',premium:'Premium'}[current.plan]||'No paid plan'):'No paid plan';
  const statusLabel=trial?`${current.trial_days_remaining} days left in 3-month trial`:current.billing_status==='non_renewing'?'Renewal off - access until period end':current.billing_status==='past_due'?'Payment needs attention':active?`Active - ${current.billing_interval==='annually'?'annual':'monthly'}`:(current.billing_status==='cancelled'?'No active subscription':state.subscriptionRequired?'Subscription required':'Development access');
  const expiry=trial&&current.trial_ends_at?`Trial ends ${new Date(current.trial_ends_at).toLocaleDateString()}`:active&&current.next_payment_date?`${current.billing_status==='non_renewing'?'Access through':'Next charge'} ${new Date(current.next_payment_date).toLocaleDateString()}`:'';
  const capacity=trial?'Standard trial: up to 5 businesses':current.plan==='premium'?'Unlimited businesses':current.plan==='basic'?'1 business':'Standard covers 2-5 businesses';
  const capacityMax=current.plan==='premium'?'Unlimited':current.plan==='basic'?'1':'5';
  const progress=capacityMax==='Unlimited'?100:Math.min(100,Math.round(owned/Number(capacityMax)*100));
  const renewal=active?(current.auto_renew===true?'On':current.auto_renew===false?'Off':'Unavailable'):'Off';
  const renewalHelp=trial?'Your trial will not charge automatically.':active?(current.auto_renew===true?'Your paid plan is set to renew. Use the switch to manage this in Paystack.':current.auto_renew===false?'No future charge is scheduled; access lasts to period end.':'Connect Paystack to check renewal status.'):'Choose a paid plan to enable recurring billing.';
  output.innerHTML=`<div class="subscription-hero-main"><div class="subscription-main-copy"><div class="subscription-plan-line"><div class="current-plan-mark">${current.plan==='premium'?'P':current.plan==='basic'?'B':'S'}</div><div class="current-plan-copy"><span>YOUR SUBSCRIPTION</span><strong>${esc(currentName)}</strong><small>${esc(statusLabel)}${expiry?' · '+esc(expiry):''}</small></div></div><div class="subscription-usage"><div class="subscription-usage-copy"><span>Business workspaces</span><strong>${owned} of ${capacityMax==='Unlimited'?'unlimited':capacityMax}</strong></div><div class="subscription-progress" role="progressbar" aria-label="Business workspaces used" aria-valuemin="0" aria-valuemax="${capacityMax==='Unlimited'?owned||1:Number(capacityMax)}" aria-valuenow="${owned}"><span style="width:${progress}%"></span></div></div></div><div class="renewal-control"><div class="renewal-control-copy"><span>Auto-renewal</span><strong class="renewal-state ${renewal==='On'?'is-on':''}">${renewal}</strong></div><button class="renewal-switch" type="button" role="switch" aria-checked="${current.auto_renew===true}" aria-label="Open Paystack to manage auto-renewal" data-manage-renewal ${!current.has_subscription?'disabled':''}><span></span></button><small>${esc(renewalHelp)}</small></div></div>`;
  renderPaymentMethod(active,trial,current);
  const configuredPlans=state.planOptions.length===6&&state.planOptions.every(x=>x.available);
  const devBanner=$('#billing-dev-banner');
  if(devBanner)devBanner.hidden=state.subscriptionRequired||configuredPlans;
  const period=state.billingPeriod;
  const unit=period==='annually'?'per year':'per month';
  const message=$('#billing-note');
  if(message)message.textContent=active?'To change plans or billing periods, cancel the current subscription in Paystack first.':'';
  $$('[data-price-unit]').forEach(el=>el.textContent=unit);
  for(const tier of ['basic','standard','premium']){
    const option=state.planOptions.find(x=>x.plan===tier&&x.interval===period);
    const other=state.planOptions.find(x=>x.plan===tier&&x.interval===(period==='annually'?'monthly':'annually'));
    const price=$(`[data-price="${tier}"]`),button=$(`[data-plan="${tier}"]`),card=$(`[data-plan-card="${tier}"]`);
    const configured=Boolean(option?.amount!=null&&option.currency);
    if(configured){const fmt=new Intl.NumberFormat(undefined,{style:'currency',currency:option.currency});price.textContent=fmt.format(option.amount/(10**fmt.resolvedOptions().maximumFractionDigits));}
    else price.textContent='Not configured';
    price.classList.toggle('price-unavailable',!configured);
    const priceUnit=price.parentElement?.querySelector('[data-price-unit]');if(priceUnit)priceUnit.hidden=!configured;
    const isCurrent=active&&current.plan===tier&&current.billing_interval===period;
    const isTrialTier=trial&&tier==='standard';
    const savings=$(`[data-savings="${tier}"]`);
    if(savings){const monthly=period==='annually'?other:option,annual=period==='annually'?option:other;const m=Number(monthly?.amount),a=Number(annual?.amount);const percent=m>0&&a>0?Math.round((1-a/(m*12))*100):0;savings.hidden=period!=='annually'||percent<=0;savings.textContent=percent>0?`Save ${percent}% with annual billing`:'';}
    const matchesBusinessCount=tier==='basic'?owned===1:tier==='standard'?owned>=2&&owned<=5:true;
    if(card){card.classList.toggle('is-current',isCurrent||isTrialTier);card.classList.toggle('is-trial',isTrialTier);}
    const label={basic:'Basic',standard:'Standard',premium:'Premium'}[tier];
    if(button){button.dataset.interval=period;button.disabled=!option?.available||active||isTrialTier||!matchesBusinessCount;button.textContent=isCurrent?'Current plan':isTrialTier?'Trial active':!matchesBusinessCount?'Change business count':active?'Current subscription active':option?.available?`${current.plan==='standard'&&tier==='premium'?'Upgrade to':'Choose'} ${label}`:'Plan unavailable';}
  }
}
function renderPaymentMethod(active,trial,current){
  const box=$('#payment-method-content');if(!box)return;
  const card=state.paymentMethod;
  if(card?.unavailable){box.innerHTML='<div class="payment-empty"><span class="payment-card-icon" aria-hidden="true">?</span><div><strong>Card details unavailable</strong><small>Reconnect Paystack to refresh the saved payment method.</small></div></div>';return;}
  if(!card){box.innerHTML=`<div class="payment-empty"><span class="payment-card-icon" aria-hidden="true">▱</span><div><strong>No saved card available</strong><small>${trial?'You can add one securely when you choose a paid plan.':'A card will appear here after Paystack confirms it.'}</small></div></div>${active&&current.has_subscription?'<button class="button secondary" type="button" data-replace-card>Replace card</button>':''}`;return;}
  const expiry=card.exp_month&&card.exp_year?`${String(card.exp_month).padStart(2,'0')}/${String(card.exp_year).slice(-2)}`:'Expiry unavailable';
  box.innerHTML=`<div class="saved-card"><span class="payment-card-icon" aria-hidden="true">▰</span><div class="saved-card-copy"><strong>${esc(card.brand)} ending in ${esc(card.last4||'••••')}</strong><small>Expires ${esc(expiry)}</small></div><div class="payment-actions">${current.has_subscription?'<button class="button secondary" type="button" data-replace-card>Replace card</button>':''}<button class="button danger-outline" type="button" data-unlink-card ${active?'disabled':''}>Unlink card</button></div></div>${active?'<p class="payment-dependency-note">This card is linked to your active subscription. Turn off renewal and wait until the paid period ends before unlinking.</p>':''}`;
}
function renderAccountPage(){
  if(!state.session)return;
  const u=state.session.user,form=$('#account-form');
  if(form&&form.dataset.accountId!==String(u.id)){form.dataset.accountId=String(u.id);form.elements.name.value=u.name||'';form.elements.email.value=u.email||'';form.elements.current_password.value='';form.elements.new_password.value='';}
  const list=$('#account-business-access');
  if(list){const items=state.workspaces.length?state.workspaces:[{id:u.company_id,name:u.company_name,role:u.role}];list.innerHTML=items.map(w=>`<div class="account-access-row"><span><strong>${esc(w.name)}</strong><small>${cap(w.role)} access</small></span><span class="access-indicator">${Number(w.id)===Number(u.company_id)?'Current':'Available'}</span></div>`).join('');}
  const manage=$('#account-manage-businesses');if(manage)manage.hidden=u.role!=='owner';
}

async function showWorkspace(session, online) {
  clearReport();
  state.session = session; device.online = online; device.epoch++;
  const ctx = context();
  $('#auth').hidden = true; $('#workspace').hidden = true; $('#loading').hidden = false;
  try {
    await db.open(); requireCurrent(ctx); device.storage = true;
    const hint = await db.hint(); requireCurrent(ctx);
    let allowed = true;
    try { allowed = localStorage.getItem('stockroom-offline-disabled') !== '1'; } catch { /* IDB still controls the hint */ }
    device.trusted = allowed && db.scope(session.user) === (hint && db.scope(hint));
    if (hint && !device.trusted && online) { await db.forget(db.scope(hint)); requireCurrent(ctx); }
    if (device.trusted) {
      device.snapshot = await db.catalog(ctx.account); requireCurrent(ctx);
      if (device.snapshot) {state.products = device.snapshot.products; device.uncertain = device.snapshot.uncertain || []; device.productsReady = true;}
    }
    await updateQueue(ctx);
    if (online) {
      try { const result=await api('/api/workspaces'); state.workspaces=result.workspaces||[]; state.subscription=result.plan||null; state.subscriptionRequired=result.subscription_required!==false; requireCurrent(ctx); }
      catch { state.workspaces=[{id:session.user.company_id,name:session.user.company_name,role:session.user.role}]; }
      if(canManageBilling()) {
        try { const result=await api('/api/billing/plans'); state.subscription=result.current||state.subscription; state.paymentMethod=result.payment_method||null; state.planOptions=result.options||[]; }
        catch { state.planOptions=[]; }
      }
    } else state.workspaces=[{id:session.user.company_id,name:session.user.company_name,role:session.user.role}];
  } catch { if (!current(ctx)) return; device.storage = false; }
  if (!current(ctx)) return;
  if (!online && !device.trusted) return showAuth('Connect to sign in. Offline access is not enabled for this device.');
  if (!device.productsReady) state.errors.products = online ? 'Waiting for the product list.' : 'No product list is saved. Go online to download it.';
  if (!online) markOffline();
  $('#loading').hidden = true; $('#workspace').hidden = false;
  navigate(location.hash.slice(1) || 'overview'); updateWorkspace();
  if (online) {
    const needsPlan = state.session?.user.subscription_status !== 'active';
    if (needsPlan) { const view=state.session?.user.role==='owner'?'billing':'subscription-required'; location.hash=view; navigate(view); }
    if (!needsPlan) { await refresh(['products','movements','sales',...(isOwner()?['users']:[])]); void syncSales(); }
    void handleBillingReturn();
  }
}
async function handleBillingReturn() {
  const params=new URLSearchParams(location.search), reference=params.get('reference');
  if(params.get('billing')!=='verify'||!reference||!state.session)return;
  try {
    await api('/api/billing/verify',{method:'POST',body:{reference}});
    const [workspaces,plans]=await Promise.all([api('/api/workspaces'),api('/api/billing/plans')]);
    state.workspaces=workspaces.workspaces||[];state.subscription=plans.current||null;state.paymentMethod=plans.payment_method||null;state.subscriptionRequired=workspaces.subscription_required!==false;state.planOptions=plans.options||[];renderPlanOptions();
    history.replaceState(history.state,'',location.pathname+location.hash);
    location.hash='billing';navigate('billing');renderWorkspaces();notify('Subscription confirmed.');
  } catch(error) { notify(error.message||'Payment could not be confirmed.'); }
}
function navigate(view) { if(view==='pricing')view='billing'; $('#profile-menu').hidden=true;$('#profile-menu-trigger').setAttribute('aria-expanded','false'); if (!['overview','products','sales','team','reports','expenses','manage-account','businesses','billing','subscription-required'].includes(view) || (view === 'team' && !isOwner()) || (view === 'reports' && !canReport()) || (view === 'expenses' && !(canReport() && expensesOn())) || (view === 'businesses' && state.session?.user.role!=='owner') || (view === 'billing' && !canManageBilling()) || (view === 'manage-account' && !device.online)) view = 'overview'; if (state.view === 'reports' && view !== 'reports') clearReport(); state.view = view; $$('.view').forEach(el => el.hidden = el.id !== `view-${view}`); $$('.nav-link').forEach(el => { const active = el.dataset.view === view; el.classList.toggle('active', active); if (active) el.setAttribute('aria-current','page'); else el.removeAttribute('aria-current'); }); $('#breadcrumb').textContent = view==='manage-account'?'Manage account':cap(view); renderReportControls(); window.StocbayExpenses?.onView(view); }
window.addEventListener('hashchange', () => {
  if(state.session){navigate(location.hash.slice(1));return;}
  if(location.hash==='#login')showAuth('','login');
  else if(location.hash==='#register')showAuth('','register');
  else if(location.hash==='#landing-workflow'||location.hash==='#landing-pricing'){showLanding();document.getElementById(location.hash.slice(1))?.scrollIntoView({behavior:'smooth'});}
  else if(!location.hash&&!$('#auth').hidden)showLanding();
});
document.addEventListener('click', event => { const button = event.target.closest('[data-go]'); if (!button) return; location.hash = button.dataset.go; navigate(button.dataset.go); });
$$('[data-public-period]').forEach(button=>button.addEventListener('click',()=>{publicPricingPeriod=button.dataset.publicPeriod;$$('[data-public-period]').forEach(tab=>{const selected=tab===button;tab.classList.toggle('active',selected);tab.setAttribute('aria-pressed',String(selected));});void loadPublicPricing();}));
$('#workspace-switcher').addEventListener('change',async event=>{
  const target=Number(event.currentTarget.value);if(!Number.isSafeInteger(target)||target===state.session?.user.company_id)return;
  event.currentTarget.disabled=true;
  try {const session=await api('/api/workspaces/switch',{method:'POST',body:{company_id:target}});signal('account');location.hash='overview';await showWorkspace(session,true);}
  catch(error){notify(error.message||'Could not switch business.');renderWorkspaces();}
  finally {event.currentTarget.disabled=false;}
});
$('#business-list').addEventListener('click',async event=>{
  const remove=event.target.closest('[data-delete-business]');
  if(remove){businessToDelete={id:Number(remove.dataset.deleteBusiness),name:remove.dataset.businessName};const form=$('#business-delete-form');form.reset();$('#business-delete-name').textContent=businessToDelete.name;$('#business-delete-input').value='';$('#business-delete-submit').disabled=true;formError(form);openDialog('business-delete-dialog');return;}
  const button=event.target.closest('[data-switch-business]');if(!button||Number(button.dataset.switchBusiness)===state.session?.user.company_id)return;
  try {const session=await api('/api/workspaces/switch',{method:'POST',body:{company_id:Number(button.dataset.switchBusiness)}});signal('account');location.hash='overview';await showWorkspace(session,true);}
  catch(error){notify(error.message||'Could not switch business.');}
});
const updateDeleteBusinessButton=()=>{const form=$('#business-delete-form');$('#business-delete-submit').disabled=!(businessToDelete&&form.elements.confirm_delete.checked&&form.elements.confirmation.value===businessToDelete.name);};
$('#business-delete-form').elements.confirmation.addEventListener('input',updateDeleteBusinessButton);
$('#business-delete-form').elements.confirm_delete.addEventListener('change',updateDeleteBusinessButton);
$('#business-delete-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget;if(!businessToDelete||!form.reportValidity())return;
  const submit=$('#business-delete-submit');setBusy(submit,true,'Deleting...');formError(form);
  try{const session=await api(`/api/workspaces/${businessToDelete.id}`,{method:'DELETE',body:{confirmation:form.elements.confirmation.value,confirm_delete:form.elements.confirm_delete.checked}});$('#business-delete-dialog').close();const removedName=businessToDelete.name;businessToDelete=null;signal('account');location.hash='overview';await showWorkspace(session,true);location.hash='businesses';navigate('businesses');notify(`${removedName} and its business data were deleted.`);}
  catch(error){formError(form,error.message||'Could not delete this business.');}
  finally{setBusy(submit,false);updateDeleteBusinessButton();}
});
$('#add-business').addEventListener('click',()=>{if(!state.session||state.session.user.role!=='owner')return;const owned=state.workspaces.filter(w=>w.role==='owner').length;const paid=Boolean(state.subscription?.billing_interval&&state.subscription?.status==='active');const trial=Boolean(state.subscription?.trial_active);const hasPlanAccess=paid||trial;const enforced=state.subscriptionRequired;if(enforced&&hasPlanAccess&&state.subscription?.plan==='basic'&&owned>=1){const note=$('#billing-note');note.textContent='Basic includes one business. Choose Standard to add up to five.';location.hash='billing';navigate('billing');return;}if(enforced&&hasPlanAccess&&state.subscription?.plan==='standard'&&owned>=5){const note=$('#billing-note');note.textContent='Standard includes two to five businesses. Choose Premium for unlimited businesses.';location.hash='billing';navigate('billing');return;}if(enforced&&!hasPlanAccess){const note=$('#billing-note');note.textContent='Choose Basic, Standard or Premium to add a business.';location.hash='billing';navigate('billing');return;}$('#billing-note').textContent='';$('#business-form').reset();openDialog('business-dialog');});
$('#business-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget;if(!form.reportValidity())return;
  const button=$('button[type=submit]',form);setBusy(button,true);formError(form);
  try {const session=await api('/api/workspaces',{method:'POST',body:{name:form.elements.name.value.trim()}});$('#business-dialog').close();signal('account');location.hash='overview';await showWorkspace(session,true);notify('Business workspace created.');}
  catch(error){formError(form,error.message||'Could not create this business.');}
  finally{setBusy(button,false);}
});
$$('[data-billing-period]').forEach(button=>button.addEventListener('click',()=>{state.billingPeriod=button.dataset.billingPeriod;$$('[data-billing-period]').forEach(tab=>{const selected=tab===button;tab.classList.toggle('active',selected);tab.setAttribute('aria-pressed',String(selected));});renderPlanOptions();}));
document.addEventListener('click',async event=>{
  const manage=event.target.closest('[data-manage-renewal]');
  if(manage&&!manage.disabled){manage.disabled=true;try{const result=await api('/api/billing/manage-link',{method:'POST',body:{}});location.assign(result.url);}catch(error){notify(error.message||'Could not open Paystack subscription management.');manage.disabled=false;}}
  const replace=event.target.closest('[data-replace-card]');
  if(replace&&!replace.disabled){setBusy(replace,true,'Sending…');try{await api('/api/billing/payment-method/replace',{method:'POST',body:{}});notify('Paystack sent a secure card update link to your account email.');}catch(error){notify(error.message||'Could not request a card update.');}finally{setBusy(replace,false);}}
  const unlink=event.target.closest('[data-unlink-card]');
  if(unlink&&!unlink.disabled)confirmAction('Unlink saved card?','This removes the reusable card from Paystack. It cannot be removed while an active subscription depends on it.',async()=>{await api('/api/billing/payment-method/unlink',{method:'POST',body:{confirm_unlink:true}});state.paymentMethod=null;const result=await api('/api/billing/plans');state.subscription=result.current||state.subscription;state.paymentMethod=result.payment_method||null;state.planOptions=result.options||[];renderPlanOptions();notify('Saved card unlinked.');},'Unlink card');
});
$('#account-manage-businesses').addEventListener('click',()=>{location.hash='businesses';navigate('businesses');});
$('#profile-menu-trigger').addEventListener('click',()=>{const menu=$('#profile-menu'),open=menu.hidden;menu.hidden=!open;$('#profile-menu-trigger').setAttribute('aria-expanded',String(open));});
$('#manage-account-menu').addEventListener('click',()=>{location.hash='manage-account';navigate('manage-account');});
document.addEventListener('pointerdown',event=>{if(!event.target.closest('.profile-menu-container')){$('#profile-menu').hidden=true;$('#profile-menu-trigger').setAttribute('aria-expanded','false');}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'){$('#profile-menu').hidden=true;$('#profile-menu-trigger').setAttribute('aria-expanded','false');}});
$('#account-form').addEventListener('submit',async event=>{
  event.preventDefault();const form=event.currentTarget;if(!form.reportValidity())return;
  const body={name:form.elements.name.value.trim(),email:form.elements.email.value.trim(),current_password:form.elements.current_password.value,new_password:form.elements.new_password.value};
  const button=$('button[type=submit]',form);setBusy(button,true,'Saving...');formError(form);
  try{const session=await api('/api/account',{method:'PUT',body});state.session=session;form.dataset.accountId=String(session.user.id);form.elements.name.value=session.user.name;form.elements.email.value=session.user.email;updateWorkspace();form.elements.current_password.value='';form.elements.new_password.value='';notify('Account details updated.');}
  catch(error){formError(form,error.message||'Could not update account details.');}
  finally{setBusy(button,false);}
});
$$('[data-plan]').forEach(button=>button.addEventListener('click',async event=>{
  const b=event.currentTarget;if(b.disabled||!state.session)return;
  setBusy(b,true,'Opening Paystack…');
  try {const result=await api('/api/billing/checkout',{method:'POST',body:{plan:b.dataset.plan,interval:b.dataset.interval}});location.assign(result.authorization_url);}
  catch(error){notify(error.message||'Could not start checkout.');setBusy(b,false);}
}));
$$('.auth-tab').forEach(tab => tab.addEventListener('click', () => { const register = tab.dataset.auth === 'register'; $$('.auth-tab').forEach(t => { const on = t === tab; t.classList.toggle('active', on); t.setAttribute('aria-pressed', String(on)); }); $('#register-fields').hidden = !register; const form = $('#auth-form'); form.elements.company.required = register; form.elements.name.required = register; form.elements.password.minLength = register ? 6 : 0; form.elements.password.autocomplete = register ? 'new-password' : 'current-password'; $('#password-hint').hidden = !register; $('#auth-title').textContent = register ? 'Create your workspace' : 'Welcome back'; $('button[type=submit]',form).innerHTML = register ? 'Create workspace <span>↗</span>' : 'Sign in <span>↗</span>'; formError(form); }));
function enterAuth(mode) { const target=`#${mode==='register'?'register':'login'}`; if(location.hash===target)showAuth('',mode);else location.hash=target; }
$('#landing').addEventListener('click',event=>{const button=event.target.closest('[data-entry-auth]');if(button)enterAuth(button.dataset.entryAuth);});
$('#auth-form').addEventListener('submit', async event => { event.preventDefault(); const form = event.currentTarget; if (!form.reportValidity()) return; const register = $('.auth-tab.active').dataset.auth === 'register'; const body = {email:form.elements.email.value.trim(),password:form.elements.password.value}; if (register) { body.company = form.elements.company.value.trim(); body.name = form.elements.name.value.trim(); if (!body.company || !body.name) return formError(form,'Please complete all required fields.'); } const button = $('button[type=submit]',form); formError(form); setBusy(button,true); try { const session = await api(register ? '/api/register' : '/api/login',{method:'POST',body}); const confirmed = await onlineSession(); if (!accountOf(session) || accountOf(confirmed) !== accountOf(session) || confirmed.csrf_token !== session.csrf_token) throw stale(); form.reset(); signal('account'); await showWorkspace(confirmed,true); const welcomeName=String(confirmed.user.name||'').trim(); notify(register ? `Welcome to Stocbay${welcomeName ? `, ${welcomeName}` : ''}.` : `Welcome back${welcomeName ? `, ${welcomeName}` : ' to Stocbay'}.`); } catch (error) { formError(form,error.message); } finally { setBusy(button,false); } });
$('#logout').addEventListener('click', async () => {
  if (!device.online) {
    if (!await StocbayUI.confirm({ title: 'Lock this workspace?', message: 'You are offline, so the server cannot sign you out. Locking clears the saved product list from this browser.', points: ['Unsent sales and drafts stay on this device.', 'Reconnect and sign out before you share this browser.'], confirmLabel: 'Lock workspace', tone: 'warning' })) return;
    await lockWorkspace(context(),'Offline access was locked. To sign out on the server, reconnect, sign in, then select Sign out. Drafts and unsent transactions were retained.');
    signal('account');
    return;
  }
  if (!await StocbayUI.confirm({ title: 'Sign out of Stocbay?', message: 'This removes offline access and the saved product list from this browser.', points: ['Unsent transactions and any draft stay here.', 'You can open them again by signing in as the same user and company.', 'Avoid shared browser profiles for sensitive sales.'], confirmLabel: 'Sign out', tone: 'warning' })) return;
  const button = $('#logout'); const ctx = context(); button.disabled = true;
  try {
    await api('/api/logout',{method:'POST'}); requireCurrent(ctx);
    try { localStorage.setItem('stockroom-offline-disabled','1'); } catch { /* IDB still controls the hint */ }
    returnToLanding();
    try { await db.forget(ctx.account); }
    catch { $('#auth-status').textContent = 'Signed out on the server, but offline data could not be cleared. Do not leave a shared browser with this site data accessible.'; }
    signal('account');
  } catch (error) { notify(error.message); } finally { button.disabled = false; }
});
function failed(key) { return `<div class="empty"><strong>Couldn’t load this information.</strong>${esc(state.errors[key])}<br><button class="text-button" data-retry="${esc(key)}">Try again ↻</button></div>`; }
async function refresh(keys) {
  const ctx = context();
  if (!current(ctx)) return;
  if (!device.online) return checkConnection();
  if (keys.includes('products')) device.verifiedCatalog = false;
  try {
    const before = await verified(ctx);
    const revision = device.storage && keys.includes('products') ? await db.revision(ctx.account) : null;
    const results = await Promise.all(keys.map(async key => {
      try {
        const response = await request('/api/' + key,{headers:syncHeaders(before.user)});
        const value = await responseData(response);
        if (!response.ok || !Array.isArray(value)) throw httpError(response,value);
        return {key,value};
      } catch (error) { return {key,error}; }
    }));
    const after = await verified(ctx);
    if (before.csrf_token !== after.csrf_token) return; // Don't display/store a response across a cookie change.
    for (const {key,value,error} of results) {
      if (error) {
        if (key === 'products' && device.productsReady) device.detail = 'Could not refresh stock. Showing the last loaded product list.';
        else state.errors[key] = error.message;
        continue;
      }
      if (key === 'products' && device.storage) {
        try {
          const saved = await db.cacheProducts(ctx.account,value,revision);
          if (!saved) { device.detail = 'Stock changed during refresh; checking again.'; continue; }
          if (device.trusted) device.snapshot = saved;
          device.uncertain = [];
        } catch { device.detail = 'The latest product list could not be saved safely for offline use.'; continue; }
      }
      state[key] = value; delete state.errors[key];
      if (key === 'products') { device.productsReady = true; device.verifiedCatalog = true; refreshSaleCatalog(); }
      if (!current(ctx)) return;
    }
    updateWorkspace();
  } catch (error) { if (current(ctx)) connectionError(error); }
}
// Uncertain requests may already be reflected in a freshly fetched snapshot.
// Never add them a second time: hide their affected quantities until reconciled.
function estimatedProducts() {
  const changes = new Map(), unknown = new Set((device.uncertain || []).map(String));
  for (const entry of device.queue) {
    const lines = entry.type === 'restock' ? [{product_id:entry.product_id, product_token:entry.body.product_token, delta:entry.body.delta}] : (entry.body.items || []).map(i => ({product_id:i.product_id, product_token:i.product_token, delta:-i.quantity}));
    for (const line of lines) {
      const key = String(line.product_id);
      const product = findById(state.products,line.product_id);
      if (entry.attempted || !sameProduct(product,line.product_token)) unknown.add(key);
      else changes.set(key,(changes.get(key) || 0) + Number(line.delta));
    }
  }
  return state.products.map(p => ({...p, quantity:unknown.has(String(p.id)) ? null : Number(p.quantity) + (changes.get(String(p.id)) || 0)}));
}
function status(p) { return p.quantity === null ? ['Check saved changes','unknown'] : p.quantity <= 0 ? ['Out of stock','out'] : p.quantity <= p.reorder_level ? ['Low stock','low'] : ['In stock','']; }
function badge(p) { const [label, cls] = status(p); return `<span class="badge ${cls}">${label}</span>`; }
function productTable(products, actions = false) {
  if (!products.length) return '<div class="empty"><strong>No products to show.</strong>Products will appear here when they are added.</div>';
  const actionColumn = actions && (canManage() || canRestock());
  const financialAccess = canSeeFinancials();
  return `<div class="table-wrap"><table><thead><tr><th>Product</th><th>Category</th><th class="numeric">Sell price</th><th class="numeric">Wholesale price</th>${financialAccess ? '<th class="numeric">Cost Price</th>' : ''}<th class="numeric">Est. stock</th><th>Status</th>${actionColumn ? '<th><span class="sr-only">Actions</span></th>' : ''}</tr></thead><tbody>${products.map(p => {
    const wholesale = p.effective_wholesale_price_cents ?? p.calculated_wholesale_price_cents;
    const missingSell = p.price_cents == null;
    const belowCost = financialAccess && !missingSell && p.cost_price_cents != null && p.cost_price_cents > p.price_cents;
    return `<tr><td data-label="Product"><span class="product-name">${esc(p.name)}</span><span class="subline">${esc(p.sku)}</span></td><td data-label="Category">${p.category ? esc(p.category) : '&mdash;'}</td><td class="numeric" data-label="Sell price">${costMoney(p.price_cents)}${missingSell ? '<span class="data-flag missing-price">Missing price</span>' : ''}${belowCost ? '<span class="data-flag margin-warning">Below cost</span>' : ''}</td><td class="numeric" data-label="Wholesale price">${costMoney(wholesale)}</td>${financialAccess ? `<td class="numeric" data-label="Cost Price" title="Saved cost price per item; remains when stock is zero">${costMoney(p.cost_price_cents)}</td>` : ''}<td class="numeric" data-label="Est. stock">${p.quantity === null ? 'Unknown' : number(p.quantity)}</td><td data-label="Status">${badge(p)}</td>${actionColumn ? `<td data-label="Actions"><div class="row-actions">${canManage() ? `<button data-action="edit-product" data-id="${esc(p.id)}">Edit</button>` : ''}${canRestock() && !device.online ? `<button data-action="adjust" data-id="${esc(p.id)}">Restock</button>` : ''}${canManage() ? `<details class="row-more-actions"><summary aria-label="More product actions">More</summary><button class="destructive" data-action="delete-product" data-id="${esc(p.id)}">Delete product</button></details>` : ''}</div></td>` : ''}</tr>`;
  }).join('')}</tbody></table></div>`;
}
function renderOverview() {
  const p = estimatedProducts();
  if (state.errors.products) { $('#metrics').innerHTML = failed('products'); $('#attention').innerHTML = failed('products'); }
  else {
    const low = p.filter(x => x.quantity !== null && x.quantity <= x.reorder_level);
    const unknown = p.some(x => x.quantity === null);
    const valueUnknown = p.some(x => x.quantity > 0 && x.price_cents == null);
    const units = p.reduce((sum,x) => sum + Number(x.quantity),0);
    const valueUnavailable = unknown || valueUnknown;
    const metrics = [
      ['Products',number(p.length),'In this workspace','&#9633;',false],
      ['Est. items',unknown ? 'Unknown' : number(units),'Current estimate','&#35;',false],
      ['Low stock',unknown ? 'Unknown' : number(low.length),'At alert level','&#9888;',false],
      ['Est. value',valueUnavailable ? 'Unknown' : money(p.reduce((sum,x) => sum + Number(x.quantity)*Number(x.price_cents),0)),'At selling price','&#8358;',valueUnknown]
    ];
    $('#metrics').innerHTML = metrics.map(m => `<div class="metric"><div class="metric-top">${m[0]}<span class="metric-icon">${m[3]}</span></div><div class="metric-value">${m[1]}</div><div class="metric-caption"><span>${m[2]}</span>${m[4] ? '<button type="button" class="metric-link" data-go="products">Set prices</button>' : ''}</div></div>`).join('');
    const nearest = [...low].sort((a,b) => Math.abs(a.quantity-a.reorder_level)-Math.abs(b.quantity-b.reorder_level)).slice(0,3);
    const attentionClear = unknown ? '<div class="attention-clear is-warning"><span aria-hidden="true">&#9888;</span><div><strong>Stock levels need a sync</strong><small>Some product quantities are unavailable.</small></div></div>' : p.length ? '<div class="attention-clear"><span aria-hidden="true">&#10003;</span><div><strong>Stock levels look good</strong><small>No products are at their low-stock alert level.</small></div></div>' : '<div class="attention-clear is-empty"><span aria-hidden="true">&#43;</span><div><strong>No products yet</strong><small>Add products to start tracking stock.</small></div><button type="button" class="metric-link" data-go="products">View products</button></div>';
    $('#attention').innerHTML = nearest.length ? productTable(nearest) : attentionClear;
  }
  if (state.errors.movements) $('#activity').innerHTML = failed('movements');
  else if (!state.movements.length) $('#activity').innerHTML = '<div class="empty"><strong>No activity yet.</strong>Stock changes and sales will appear here.</div>';
  else $('#activity').innerHTML = `<ul class="log-feed" aria-label="Recent activity">${state.movements.slice(0,8).map(m => { const up = m.delta >= 0; return `<li class="log-item ${up ? 'is-in' : 'is-out'}"><span class="log-ic" aria-hidden="true">${up ? '&#8593;' : '&#8595;'}</span><div class="log-main"><strong>${esc(m.name)}</strong><span class="log-meta">${esc(m.reason)} &middot; ${esc(compactDate(m.created_at))}${m.sku ? ` &middot; ${esc(m.sku)}` : ''}</span></div><div class="log-side"><span class="log-delta">${m.delta > 0 ? '+' : ''}${number(m.delta)}</span><small>Now ${number(m.quantity_after)}</small></div></li>`; }).join('')}</ul>`;
}
function renderProducts() {
  const categorySelect = $('#product-category-filter');
  const previousCategory = categorySelect.value;
  const categories = [...new Set(state.products.map(p => String(p.category || '').trim()).filter(Boolean))]
    .sort((a,b) => a.localeCompare(b,undefined,{sensitivity:'base'}));
  const hasUncategorized = state.products.some(p => !String(p.category || '').trim());
  const categoryOptions = ['<option value="all">All categories</option>', ...categories.map(category => `<option value="cat:${esc(encodeURIComponent(category))}">${esc(category)}</option>`), ...(hasUncategorized ? ['<option value="uncategorized">Uncategorized</option>'] : [])];
  categorySelect.innerHTML = categoryOptions.join('');
  if ([...categorySelect.options].some(option => option.value === previousCategory)) categorySelect.value = previousCategory;
  else categorySelect.value = 'all';
  const offlineNote = $('#products-offline-note');
  offlineNote.hidden = device.online;
  offlineNote.textContent = device.productsReady && device.snapshot
    ? 'Offline: showing the product list saved on this device. Stock estimates include saved changes and will sync when you reconnect.'
    : device.productsReady
      ? 'Offline: showing products already loaded in this session. Turn on offline access while online to keep the list available after a reload.'
      : 'No product list is saved on this device. Connect, turn on offline access, and load Products to save a list for offline use.';
  $('#delete-all-products').hidden = !isOwner();
  $('#products-danger-zone').hidden = !isOwner();
  $('#delete-all-products').disabled = state.products.length === 0 || Boolean(state.errors.products);
  if (state.errors.products) { $('#product-count').textContent = number(state.products.length); return void ($('#products-list').innerHTML = failed('products')); }
  const query = $('#product-search').value.trim().toLowerCase();
  const belowCostOption = $('#product-filter option[value="below-cost"]');
  belowCostOption.hidden = !canSeeFinancials();
  if (!canSeeFinancials() && $('#product-filter').value === 'below-cost') $('#product-filter').value = 'all';
  const filter = $('#product-filter').value;
  const categoryFilter = categorySelect.value;
  const selectedCategory = categoryFilter.startsWith('cat:') ? decodeURIComponent(categoryFilter.slice(4)) : '';
  const list = estimatedProducts().filter(p => {
    const matchesSearch = [p.name,p.sku,p.category].some(x => String(x || '').toLowerCase().includes(query));
    const normalizedCategory = String(p.category || '').trim();
    const matchesCategory = categoryFilter === 'all' || (categoryFilter === 'uncategorized' ? !normalizedCategory : normalizedCategory === selectedCategory);
    const wholesale = p.effective_wholesale_price_cents ?? p.calculated_wholesale_price_cents;
    const matchesFilter = filter === 'missing-sell' ? p.price_cents == null : filter === 'missing-wholesale' ? wholesale == null : filter === 'below-cost' ? canSeeFinancials() && p.price_cents != null && p.cost_price_cents != null && p.cost_price_cents > p.price_cents : true;
    return matchesSearch && matchesCategory && matchesFilter;
  });
  const filtering = Boolean(query) || filter !== 'all' || categoryFilter !== 'all';
  $('#product-count').textContent = filtering ? `${number(list.length)} of ${number(state.products.length)}` : number(state.products.length);
  $('#products-list').innerHTML = !list.length && filtering ? '<div class="empty"><strong>No matching products.</strong>Adjust the search or filters.</div>' : productTable(list,true);
}
function renderSales() {
  renderSalesProductSearch();
  if (state.errors.sales) return void ($('#sales-list').innerHTML = failed('sales'));
  const fin = canSeeFinancials();

  function saleInvoice(s) {
    const items = s.items || [];

    // Line items table rows
    const itemRows = items.map(i => {
      const lineTotal = i.quantity * i.unit_price_cents;
      const hasDiscount = i.discount_cents != null && i.discount_cents > 0;
      const hasOriginal = i.original_price_cents != null && i.original_price_cents !== i.unit_price_cents;
      return `<tr>
        <td class="inv-cell-name">
          <strong>${esc(i.name)}</strong>
          ${i.sku ? `<span class="inv-sku">SKU: ${esc(i.sku)}</span>` : ''}
          ${i.price_type ? `<span class="inv-price-type">${esc(i.price_type)}</span>` : ''}
        </td>
        <td class="inv-cell-num">${number(i.quantity)}</td>
        <td class="inv-cell-num">
          ${money(i.unit_price_cents)}
          ${hasOriginal ? `<span class="inv-original-price">${money(i.original_price_cents)}</span>` : ''}
        </td>
        ${hasDiscount ? `<td class="inv-cell-num inv-discount">−${money(i.discount_cents)}</td>` : `<td class="inv-cell-num inv-no-discount">—</td>`}
        <td class="inv-cell-num inv-line-total">${money(lineTotal)}</td>
        ${fin ? `<td class="inv-cell-num inv-profit">${profitMoney(i.gross_profit_cents)}</td>` : ''}
      </tr>`;
    }).join('');

    // Totals block
    const subtotal = items.reduce((sum, i) => sum + i.quantity * i.unit_price_cents, 0);
    const totalDiscount = items.reduce((sum, i) => sum + (i.discount_cents || 0), 0);
    const hasAnyDiscount = items.some(i => i.discount_cents != null && i.discount_cents > 0);
    const totalProfit = fin && items.every(i => i.gross_profit_cents != null)
      ? items.reduce((sum, i) => sum + i.gross_profit_cents, 0) : null;

    const totalsRows = [
      hasAnyDiscount ? `<tr class="inv-totals-sub"><td colspan="${fin ? 4 : 3}">Subtotal before discounts</td><td>${money(subtotal)}</td>${fin ? '<td></td>' : ''}</tr>` : '',
      hasAnyDiscount ? `<tr class="inv-totals-sub"><td colspan="${fin ? 4 : 3}">Total discounts</td><td class="inv-discount">−${money(totalDiscount)}</td>${fin ? '<td></td>' : ''}</tr>` : '',
      `<tr class="inv-totals-final"><td colspan="${fin ? 4 : 3}"><strong>Total charged</strong></td><td><strong>${money(s.total_cents)}</strong></td>${fin ? `<td class="inv-profit">${totalProfit !== null ? profitMoney(totalProfit) : ''}</td>` : ''}</tr>`,
    ].join('');

    return `
<article class="inv-card">
  <header class="inv-header">
    <div class="inv-header-left">
      <span class="inv-number">Sale #${esc(s.id)}</span>
      <span class="inv-date">${esc(date(s.created_at))}</span>
    </div>
    <div class="inv-header-right">
      <span class="inv-by">Recorded by <strong>${esc(s.created_by)}</strong></span>
      <span class="inv-total-badge">${money(s.total_cents)}</span>
    </div>
  </header>
  ${s.note ? `<div class="inv-note"><span>Note</span>${esc(s.note)}</div>` : ''}
  <div class="table-wrap" role="region" aria-label="Sale items" tabindex="0">
    <table class="inv-table">
      <thead>
        <tr>
          <th class="inv-th-name">Product</th>
          <th class="inv-th-num">Qty</th>
          <th class="inv-th-num">Unit price</th>
          <th class="inv-th-num">Discount</th>
          <th class="inv-th-num">Line total</th>
          ${fin ? '<th class="inv-th-num">Profit</th>' : ''}
        </tr>
      </thead>
      <tbody>${itemRows}</tbody>
      <tfoot>${totalsRows}</tfoot>
    </table>
  </div>
</article>`;
  }

  $('#sales-list').innerHTML = state.sales.length
    ? state.sales.map(saleInvoice).join('')
    : '<div class="empty"><strong>No sales yet.</strong>Sales will appear here.</div>';
}
function renderTeam() { if (!isOwner()) return; $('#team-count').textContent = state.users.length ? number(state.users.length) : ''; if (state.errors.users) return void ($('#team-list').innerHTML = failed('users')); $('#team-list').innerHTML = state.users.length ? `<div class="table-wrap" role="region" aria-label="Team table" tabindex="0"><table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody>${state.users.map(u => `<tr><td class="product-name">${esc(u.name)}</td><td>${esc(u.email)}</td><td>${u.role === 'owner' ? '<span class="badge">Owner</span>' : `<label class="sr-only" for="role-${esc(u.id)}">Role for ${esc(u.name)}</label><select class="role-select" id="role-${esc(u.id)}" data-role-id="${esc(u.id)}">${['manager','staff','viewer'].map(r => `<option value="${r}" ${u.role === r ? 'selected' : ''}>${cap(r)}</option>`).join('')}</select>`}</td><td>${u.role !== 'owner' ? `<div class="row-actions"><button class="destructive" data-action="disable-user" data-id="${esc(u.id)}">Disable</button></div>` : '—'}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty"><strong>No teammates yet.</strong>Add a teammate to get started.</div>'; }
function renderAll() { renderOverview(); renderProducts(); renderSales(); renderTeam(); renderSync(); }
$('#product-search').addEventListener('input',renderProducts);
$('#product-filter').addEventListener('change',renderProducts);
$('#product-category-filter').addEventListener('change',renderProducts);
$$('.close-dialog').forEach(button => button.addEventListener('click', () => button.closest('dialog').close()));
function openDialog(id) { const dialog = $('#'+id); formError(dialog); dialog.showModal(); }
function findById(list,id) { return list.find(item => String(item.id) === String(id)); }
$('#add-product').addEventListener('click', () => { if (!canManage()) return; const form = $('#product-form'); form.reset(); form.dataset.dirty='0'; form.dataset.wholesaleManual='0'; form.elements.id.value = ''; form.elements.price.required = true; form.elements.quantity.required = true; $('#edit-product-actions').hidden = true; $('#initial-quantity-label').hidden = false; $('#purchase-cost-label').hidden = false; fCostEnabled(form,true); updateWholesaleInput(form); $('#product-dialog-title').textContent = 'Add product'; openDialog('product-dialog'); });
function editProduct(product) { const f = $('#product-form'); f.reset(); f.dataset.dirty='0'; f.dataset.wholesaleManual=product.wholesale_price_cents == null ? '0' : '1'; f.elements.id.value = product.id; f.elements.name.value = product.name; f.elements.sku.value = product.sku; f.elements.category.value = product.category || ''; f.elements.price.value = product.price_cents == null ? '' : (product.price_cents / 100).toFixed(2); f.elements.wholesale_price.value = ((product.effective_wholesale_price_cents ?? product.calculated_wholesale_price_cents) == null ? '' : ((product.wholesale_price_cents ?? product.effective_wholesale_price_cents ?? product.calculated_wholesale_price_cents) / 100).toFixed(2)); f.elements.price.required = false; f.elements.reorder_level.value = product.reorder_level; f.elements.quantity.required = false; $('#edit-product-actions').hidden = false; $('#initial-quantity-label').hidden = true; $('#purchase-cost-label').hidden = true; fCostEnabled(f,false); updateWholesaleHint(f); $('#product-dialog-title').textContent = 'Edit product'; openDialog('product-dialog'); }
function derivedWholesale(priceCents,costCents) { return Number.isSafeInteger(priceCents) && Number.isSafeInteger(costCents) && costCents < priceCents ? Math.floor((priceCents+costCents)/2) : null; }
function updateWholesaleHint(form) { const price=parsePrice(form.elements.price.value.trim()), raw=form.elements.wholesale_price.value.trim(), wholesale=raw ? parsePrice(raw) : null, id=form.elements.id.value, product=id ? findById(state.products,id) : null, rawCost=form.elements.purchase_cost.value.trim(), cost=rawCost ? parsePrice(rawCost) : product?.cost_price_cents, manual=form.dataset.wholesaleManual==='1'; let message; if(manual) message=Number.isSafeInteger(wholesale) && Number.isSafeInteger(price) && wholesale < price ? 'Manual wholesale price. Choose Use calculated price to return to automatic calculation.' : 'Wholesale price must be lower than the selling price.'; else if(Number.isSafeInteger(price) && Number.isSafeInteger(cost) && cost >= price) message=''; else if(Number.isSafeInteger(price) && Number.isSafeInteger(cost)) message=`Calculated automatically: ${money(derivedWholesale(price,cost))}. Edit the value to set a manual price.`; else message='Enter both Selling Price and Cost Price to calculate automatically. You can also enter a manual wholesale price.'; $('#wholesale-price-hint').textContent=message; $('#wholesale-auto').hidden=!manual; }
function updateWholesaleInput(form) { if (form.dataset.wholesaleManual !== '1') { const price=parsePrice(form.elements.price.value.trim()); const id=form.elements.id.value, product=id ? findById(state.products,id) : null; const rawCost=form.elements.purchase_cost.value.trim(); const cost=rawCost ? parsePrice(rawCost) : product?.cost_price_cents; const wholesale=derivedWholesale(price,cost); form.elements.wholesale_price.value=wholesale == null ? '' : (wholesale/100).toFixed(2); } updateWholesaleHint(form); }
$('#product-form').addEventListener('input',event=>{const f=$('#product-form');if(f.elements.id.value)f.dataset.dirty='1';if(event.target.matches('[name="wholesale_price"]')){f.dataset.wholesaleManual=event.target.value.trim() ? '1' : '0';if(f.dataset.wholesaleManual==='0')updateWholesaleInput(f);else updateWholesaleHint(f);}else if(event.target.matches('[name="price"],[name="purchase_cost"]'))updateWholesaleInput(f);});
$('#wholesale-auto').addEventListener('click',()=>{const f=$('#product-form');f.dataset.wholesaleManual='0';f.dataset.dirty=f.elements.id.value?'1':f.dataset.dirty;updateWholesaleInput(f);});
$('#edit-open-stock').addEventListener('click',()=>{const f=$('#product-form');if(f.dataset.dirty==='1')return formError(f,'Save product details before adjusting stock.');const p=findById(state.products,f.elements.id.value);if(!p)return;$('#product-dialog').close();setTimeout(()=>adjustProduct(p),0);});
$('#edit-open-cost').addEventListener('click',()=>{const f=$('#product-form');if(f.dataset.dirty==='1')return formError(f,'Save product details before changing the cost price.');const p=findById(state.products,f.elements.id.value);if(!p)return;$('#product-dialog').close();setTimeout(()=>setCostProduct(p),0);});
function fCostEnabled(form, enabled) { form.elements.purchase_cost.disabled = !enabled; }
function parsePrice(value) { const match = String(value).match(/^(\d+)(?:\.(\d{1,2}))?$/); return match ? Number(match[1]) * 100 + Number((match[2] || '').padEnd(2,'0')) : NaN; }
$('#product-form').addEventListener('submit', async event => { event.preventDefault(); const f = event.currentTarget; if (!f.reportValidity()) return; const name = f.elements.name.value.trim(), sku = f.elements.sku.value.trim(), rawPrice = f.elements.price.value.trim(), cents = rawPrice ? parsePrice(rawPrice) : null, id = f.elements.id.value; if (!name || !sku || (rawPrice && !Number.isSafeInteger(cents)) || (!id && cents === null)) return formError(f,'Enter a name, product code, and a valid selling price when adding a product.'); const rawWholesale=f.dataset.wholesaleManual==='1' ? f.elements.wholesale_price.value.trim() : ''; const wholesale=rawWholesale ? parsePrice(rawWholesale) : null; if(rawWholesale && !Number.isSafeInteger(wholesale)) return formError(f,'Enter a valid wholesale price with up to two decimal places.'); if(rawWholesale && (cents == null || wholesale >= cents)) return formError(f,'Wholesale price must be lower than the selling price. Check the cost price or enter a lower wholesale price.'); const body = {name,sku,category:f.elements.category.value.trim(),price_cents:cents,wholesale_price_cents:wholesale,reorder_level:Number(f.elements.reorder_level.value)}; if (!id) { body.quantity = Number(f.elements.quantity.value); const raw = f.elements.purchase_cost.value.trim(); if (raw !== '') { const purchase = parsePrice(raw); if (!Number.isSafeInteger(purchase)) return formError(f,'Enter a valid purchase cost with up to two decimal places, or leave it blank if unknown.'); body.purchase_cost_cents = purchase; } } const button = $('button[type=submit]',f); setBusy(button,true); formError(f); try { await api('/api/products' + (id ? '/'+encodeURIComponent(id) : ''),{method:id?'PUT':'POST',body}); $('#product-dialog').close(); await refresh(['products','movements']); notify(id ? 'Product updated.' : 'Product added.'); } catch (error) { formError(f,error.message); } finally { setBusy(button,false); } });
function updateRestockCost() { const f = $('#adjust-form'); const positive = Number(f.elements.delta.value) > 0; $('#restock-cost-label').hidden = !positive; f.elements.purchase_cost.disabled = !positive; f.elements.purchase_cost.required = false; }
$('#adjust-form').elements.delta.addEventListener('input',updateRestockCost);
function adjustProduct(p) { const f = $('#adjust-form'); f.reset(); f.elements.id.value = p.id; f.dataset.productToken = p.product_token || ''; f.dataset.productName = p.name || ''; f.dataset.productSku = p.sku || ''; f.elements.purchase_cost.placeholder=p.cost_price_cents == null ? 'Optional; leave blank if unknown' : 'Optional; blank keeps saved cost price'; updateRestockCost(); const estimate = findById(estimatedProducts(),p.id); $('#adjust-product').textContent = `${p.name} · ${estimate.quantity === null ? 'unknown' : number(estimate.quantity)} estimated items left`; openDialog('adjust-dialog'); }
$('#adjust-form').addEventListener('submit', async event => {
  event.preventDefault(); const f = event.currentTarget, ctx = context();
  if (!canRestock() || !f.reportValidity()) return;
  const delta = Number(f.elements.delta.value), reason = f.elements.reason.value.trim(), productId = Number(f.elements.id.value);
  if (!Number.isSafeInteger(delta) || !delta || Math.abs(delta) > 1000000000 || !reason || !findById(state.products,productId)) return formError(f,'Enter a valid non-zero whole number, a reason, and a listed product.');
  if (delta < 0 && !device.online) return formError(f,'Negative stock corrections require an online connection.');
  if (delta < 0 && device.queue.length) return formError(f,'Send or resolve saved changes before reducing stock.');
  const product = findById(state.products,productId);
  if (delta > 0 && !validProductToken(f.dataset.productToken)) return formError(f,catalogNeeded);
  if (delta > 0 && !sameProduct(product,f.dataset.productToken)) return formError(f,'Product changed — close this form and select the product again.');
  const rawPurchase=delta > 0 ? f.elements.purchase_cost.value.trim() : '';
  const purchase = rawPurchase ? parsePrice(rawPurchase) : null;
  if (rawPurchase && !Number.isSafeInteger(purchase)) return formError(f,'Enter the cost price per item with up to two decimal places, or leave it blank to keep the saved cost.');
  const button = $('button[type=submit]',f); setBusy(button,true); formError(f); let saved = false;
  try {
    if (delta < 0) { await emptyQueueAction(ctx, () => api(`/api/products/${productId}/adjust`,{method:'POST',body:{delta,reason}})); await refresh(['products','movements']); notify('Stock correction recorded.'); }
    else {
      const id = db.uuid();
      await queueWrite(ctx, () => db.append(ctx.account,{id,type:'restock',product_id:productId,at:Date.now(),status:'pending',product_snapshot:{name:f.dataset.productName,sku:f.dataset.productSku},body:{delta,reason,purchase_cost_cents:purchase,client_adjustment_id:id,product_token:f.dataset.productToken}}));
      saved = true; signal('queue'); if (!current(ctx)) return;
      notify('Restock saved on this device. It is not recorded until the server confirms.');
      try { await updateQueue(ctx); } catch { device.detail = 'Restock was saved, but the queue could not be read. Reload or check browser storage.'; }
      void syncSales();
    }
    if (current(ctx)) $('#adjust-dialog').close();
  } catch (error) { if (current(ctx)) formError(f,saved ? 'Restock was saved. Reload to check the queue before trying again.' : (error.message || 'Restock was not saved. Check device storage.')); }
  finally { setBusy(button,false); }
});
// Serialize queue writes and online-only actions across upgraded tabs, using the same lock as sync.
function queueWrite(ctx, action) {
  if (!navigator.locks) return action(); // Saved transactions can still be queued without sync support.
  return navigator.locks.request(`stockroom-sync:${ctx.account}`, async () => { requireCurrent(ctx); return action(); });
}
async function emptyQueueAction(ctx, action) {
  if (!device.online || !device.storage) throw new Error('An online connection and readable device queue are required.');
  if (!navigator.locks) throw new Error('This action requires browser Web Locks to preserve transaction order.');
  return navigator.locks.request(`stockroom-sync:${ctx.account}`, async () => {
    requireCurrent(ctx);
    if (!device.online || !canManage()) throw new Error('An online owner or manager session is required.');
    if ((await db.list(ctx.account)).length) throw new Error('Send or resolve saved changes on this device before continuing.');
    return action();
  });
}
function setCostProduct(p) {
  const f = $('#set-cost-form'); f.reset(); f.elements.id.value = p.id; f.elements.purchase_cost.value=p.cost_price_cents == null ? '' : (p.cost_price_cents/100).toFixed(2);
  $('#set-cost-product').textContent = `${p.name} · Saved cost price per item: ${costMoney(p.cost_price_cents)}. Last confirmed by the server.`;
  openDialog('set-cost-dialog');
}
$('#set-cost-form').addEventListener('submit', async event => {
  event.preventDefault(); const f = event.currentTarget, ctx = context();
  if (!canManage() || !f.reportValidity()) return;
  const id = f.elements.id.value, purchase = parsePrice(f.elements.purchase_cost.value.trim());
  if (!findById(state.products,id) || !Number.isSafeInteger(purchase)) return formError(f,'Choose a listed product and enter a valid purchase cost with up to two decimal places.');
  const button = $('button[type=submit]',f); setBusy(button,true); formError(f);
  try {
    await emptyQueueAction(ctx, () => api(`/api/products/${encodeURIComponent(id)}/set-cost`,{method:'POST',body:{purchase_cost_cents:purchase}}));
    if (!current(ctx)) return;
    $('#set-cost-dialog').close(); signal('catalog-invalid'); await refresh(['products','movements']); notify('Cost price updated; historical sales were not changed.');
  } catch (error) { if (current(ctx)) formError(f,error.message); } finally { setBusy(button,false); }
});
let confirmation;
function confirmAction(title,message,action,label) { $('#confirm-title').textContent = title; $('#confirm-message').textContent = message; $('#confirm-action').textContent = label; confirmation = action; openDialog('confirm-dialog'); }
$('#confirm-action').addEventListener('click', async event => { const b = event.currentTarget; setBusy(b,true); formError($('#confirm-dialog')); try { await confirmation(); $('#confirm-dialog').close(); } catch (error) { formError($('#confirm-dialog'),error.message); } finally { setBusy(b,false); } });
function updateDeleteAllConfirmation() {
  const form = $('#delete-all-products-form');
  const typed = form.elements.confirmation.value;
  const business = $('#delete-all-products-business').textContent;
  $('#delete-all-products-submit').disabled = typed !== business || !form.elements.acknowledge.checked;
}
$('#delete-all-products').addEventListener('click', () => {
  if (!isOwner() || !state.products.length) return;
  const form = $('#delete-all-products-form'); form.reset(); formError(form);
  $('#delete-all-products-business').textContent = state.session.user.company_name;
  $('#delete-all-products-count').textContent = `${number(state.products.length)} products are currently listed. The server will verify the count before deleting.`;
  $('#delete-all-products-submit').disabled = true;
  openDialog('delete-all-products-dialog');
});
$('#delete-all-products-form').elements.confirmation.addEventListener('input',updateDeleteAllConfirmation);
$('#delete-all-products-form').elements.acknowledge.addEventListener('change',updateDeleteAllConfirmation);
$('#delete-all-products-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.currentTarget,ctx=context(),submit=$('#delete-all-products-submit');
  if(!isOwner()||!form.reportValidity()||submit.disabled)return;
  setBusy(submit,true,'Deleting...');formError(form);
  try {
    const result=await emptyQueueAction(ctx,()=>api('/api/products/delete-all',{method:'POST',body:{confirmation:form.elements.confirmation.value,acknowledge:form.elements.acknowledge.checked,confirm_delete:true,expected_count:state.products.length}}));
    if(!current(ctx))return;
    $('#delete-all-products-dialog').close();
    signal('catalog-invalid');
    await refresh(['products','movements']);
    notify(`${number(result.deleted)} products deleted. Sales history was preserved.`);
  } catch(error) { if(current(ctx))formError(form,error.message||'Products could not be deleted.'); }
  finally { setBusy(submit,false);updateDeleteAllConfirmation(); }
});
document.addEventListener('click', async event => { const retry = event.target.closest('[data-retry]'); if (retry) { retry.disabled = true; await refresh([retry.dataset.retry]); return; } const button = event.target.closest('[data-action]'); if (!button) return; const id = button.dataset.id; const p = findById(state.products,id); if (button.dataset.action === 'set-cost' && p && canManage()) setCostProduct(p); if (button.dataset.action === 'edit-product' && p && canManage()) editProduct(p); if (button.dataset.action === 'adjust' && p && canRestock()) adjustProduct(p); if (button.dataset.action === 'delete-product' && p && canManage()) { const hasSales=Number(p.sale_count)>0; const title=hasSales?'Delete product with sales?':'Delete product?'; const message=hasSales?`Remove ${p.name} from Products? Its confirmed sales and stock movement history will be retained for records and reports. It will no longer be available to sell. Sync this device and other devices first; pending offline changes may not sync after deletion.`:`Delete ${p.name}? This also removes its stock movement history. Sync other devices first.`; confirmAction(title,message,async()=>{await api(`/api/products/${encodeURIComponent(id)}`,{method:'DELETE',body:{confirm_sales:hasSales}});await refresh(['products','movements']);notify(hasSales?'Product removed from Products. Sales history was preserved.':'Product deleted.');},hasSales?'Delete from Products':'Delete product'); } if (button.dataset.action === 'disable-user' && isOwner()) { const u = findById(state.users,id); if (u && u.role !== 'owner') confirmAction('Disable teammate?', `${u.name} will lose access to this workspace.`, async () => { await api(`/api/users/${encodeURIComponent(id)}/disable`,{method:'POST'}); await refresh(['users']); notify('Teammate disabled.'); },'Disable access'); } });
$('#add-user').addEventListener('click', () => { if (!isOwner()) return; $('#user-form').reset(); openDialog('user-dialog'); });
$('#user-form').addEventListener('input', () => formError($('#user-form')));
$('#user-form').addEventListener('submit', async event => { event.preventDefault(); const f = event.currentTarget; if (!f.reportValidity()) return; const body = {name:f.elements.name.value.trim(),email:f.elements.email.value.trim(),password:f.elements.password.value,role:f.elements.role.value}; if (!body.name) return formError(f,'Enter a name.'); if (body.password && (body.password.length < 6 || body.password.length > 256)) return formError(f,'Password must be 6 to 256 characters'); const b = $('button[type=submit]',f); setBusy(b,true); formError(f); try { await api('/api/users',{method:'POST',body}); $('#user-dialog').close(); await refresh(['users']); notify('Teammate added.'); } catch (error) { formError(f,error.message); } finally { setBusy(b,false); } });
$('#team-list').addEventListener('change', async event => { const el = event.target.closest('[data-role-id]'); if (!el || !isOwner()) return; const user = findById(state.users,el.dataset.roleId); if (!user) return; el.disabled = true; try { await api(`/api/users/${encodeURIComponent(user.id)}/role`,{method:'POST',body:{role:el.value}}); await refresh(['users']); notify('Role updated.'); } catch (error) { el.value = user.role; notify(error.message); } finally { el.disabled = false; } });

// Keep locally saved transactions visible separately from confirmed server history.
function renderSync() {
  if (!state.session) return;
  const blocked = device.queue.filter(entry => entry.status === 'blocked').length;
  const pending = device.queue.length - blocked;
  const title = device.online ? 'Online' : 'Offline';
  $('.sync-panel').dataset.mode = !device.storage ? 'error' : device.online ? 'online' : 'offline';
  const statusText = `${title} · ${device.syncing ? 'Checking saved changes' : `${pending} pending, ${blocked} blocked`}`;
  if ($('#sync-status').textContent !== statusText) $('#sync-status').textContent = statusText;
  const detail = [device.detail];
  if (blocked) detail.push(`${blocked} blocked. Later changes are paused.`);
  if (!device.storage) detail.push('Browser storage unavailable; changes cannot be saved.');
  else if (!device.online) detail.push(device.snapshot ? `Offline · saved ${date(new Date(device.snapshot.at).toISOString())}` : 'Connect to load products.');
  else if (device.trusted && device.snapshot && device.shell) detail.push('Offline access ready.');
  else if (device.trusted) detail.push('Preparing offline access…');
  else detail.push('Offline access off.');
  $('#sync-detail').textContent = detail.filter(Boolean).join(' ');
  $('#trust-device').hidden = !device.online || !device.storage || device.trusted;
  const untrust = $('#untrust-device');
  untrust.hidden = !device.storage || !device.trusted;
  untrust.disabled = !device.online;
  untrust.title = device.online ? '' : 'Reconnect to turn off offline access.';
  $('#new-sale').disabled = !device.storage || (!device.online && !device.trusted);
  renderReportControls();
  const queueProductName = (id, token, snapshot) => {
    const product = findById(state.products,id);
    if (snapshot?.name) return `${snapshot.name}${snapshot.sku ? ' · ' + snapshot.sku : ''}${product && !sameProduct(product,token) ? ' (Product changed — check transaction)' : ''}`;
    return sameProduct(product,token) ? product.name : `Product #${id} · Product changed — check transaction`;
  };
  $('#queued-sales-heading').hidden = !device.queue.length && device.storage;
  const markup = device.queue.length ? device.queue.map(entry => {
    const restock = entry.type === 'restock';
    const lines = restock
      ? `<li>${esc(queueProductName(entry.product_id,entry.body.product_token,entry.product_snapshot))} · +${number(entry.body.delta)} · Cost price: ${entry.body.purchase_cost_cents == null ? 'keep saved price (if known)' : costMoney(entry.body.purchase_cost_cents)}</li>`
      : (entry.body.items || []).map((item,index) => {
          const snapshot=entry.item_snapshots?.[index]||{};
          const reference=snapshot.reference_price_cents;
          const discount=Number.isSafeInteger(item.unit_price_cents)&&Number.isSafeInteger(reference)?(reference-item.unit_price_cents)*item.quantity:null;
          const prices=Number.isSafeInteger(item.unit_price_cents) ? ` | Sold ${money(item.unit_price_cents)} each | Reference ${reference==null?'Unknown':`${money(reference)} each`} | Discount ${discount==null?'Unknown':money(discount)}` : '';
          return `<li>${esc(queueProductName(item.product_id,item.product_token,snapshot))} - ${number(item.quantity)} sold${prices}</li>`;
        }).join('');
    return `<article class="sale-card queued-sale"><div class="sale-card-head"><div><strong>${restock ? 'Restock' : 'Sale'}</strong><span class="subline">${esc(date(new Date(entry.at).toISOString()))} · Ref ${esc(entry.id.slice(0,8))}</span></div><span class="badge ${entry.status === 'blocked' ? 'blocked' : ''}">${entry.status === 'blocked' ? 'Blocked' : 'Pending'}</span></div><ul>${lines}</ul>${entry.body.note || entry.body.reason ? `<p>${esc(entry.body.note || entry.body.reason)}</p>` : ''}${entry.status === 'blocked' ? `<p><strong>Not confirmed:</strong> ${esc(entry.reason)}</p><button class="text-button" type="button" data-discard="${esc(entry.id)}">Discard blocked ${restock ? 'restock' : 'sale'}</button>` : ''}</article>`;
  }).join('') : device.storage ? '<div class="queue-clear"><span aria-hidden="true">&#10003;</span><strong>All local changes synced</strong><span>0 pending, 0 blocked</span></div>' : '<div class="empty">The local change queue is unavailable right now.</div>';
  if (lastQueueMarkup !== markup) { $('#queued-sales').innerHTML = markup; lastQueueMarkup = markup; }
}
async function updateQueue(ctx) {
  const queue = await db.list(ctx.account);
  const snapshot = device.trusted ? await db.catalog(ctx.account) : null;
  if (current(ctx)) { device.queue = queue; if (snapshot) { device.snapshot = snapshot; state.products = snapshot.products; device.uncertain = snapshot.uncertain || []; } renderAll(); }
}
function markOffline() {
  clearReport();
  device.online = false; device.verifiedCatalog = false;
  state.sales = []; state.movements = []; state.users = [];
  state.errors.sales = state.errors.movements = 'This information requires an online connection.';
  if (device.snapshot) { state.products = device.snapshot.products; device.uncertain = device.snapshot.uncertain || []; device.productsReady = true; delete state.errors.products; }
  else if (!device.productsReady) state.errors.products = 'No product list is saved. Go online to download it.';
}
function connectionError(error) {
  if (!state.session) return;
  device.detail = error.message;
  markOffline(); updateWorkspace();
}
let syncing;
function syncSales() {
  if (syncing || !device.online || !device.storage || Date.now() < device.retryAt) return syncing;
  device.retryAt = 0;
  const ctx = context();
  const run = async () => {
    if (!current(ctx)) return;
    device.syncing = true; renderSync();
    let committed = false;
    try {
      const batch = (await db.list(ctx.account)).slice(0, 10);
      for (const queued of batch) {
        requireCurrent(ctx);
        const entry = await db.entry(ctx.account,queued.id);
        if (!entry) continue;
        if (entry.status === 'blocked') break;
        const session = await verified(ctx); // Direct, no-store, online session check just before each POST.
        requireCurrent(ctx);
        if (!device.online) break;
        const restock = entry.type === 'restock';
        const allowed = restock ? ['owner','manager'].includes(session.user.role) : ['owner','manager','staff'].includes(session.user.role);
        if (!allowed) { await db.settle(ctx.account,entry.id,'block',`Your current role cannot send this ${restock ? 'restock' : 'sale'}.`); signal('queue'); break; }
        if (!await db.attempted(ctx.account,entry.id)) break;
        await updateQueue(ctx);
        requireCurrent(ctx); if (!device.online) break;
        const response = await request(restock ? `/api/products/${encodeURIComponent(entry.product_id)}/adjust` : '/api/sales',{method:'POST',headers:{...syncHeaders(session.user),'X-CSRF-Token':session.csrf_token},body:entry.body});
        const data = await responseData(response);
        // A request may already have committed when the browser loses the response. Only
        // remove after a valid confirmation; otherwise keep the same UUID for retry.
        if (response.ok && Number.isSafeInteger(data?.id) && (restock ? Number.isSafeInteger(data?.quantity) && data.quantity >= 0 && typeof data.replayed === 'boolean' : Number.isFinite(data?.total_cents))) {
          if (await db.settle(ctx.account,entry.id,'commit')) {
            committed = true; signal('catalog-invalid'); signal('queue');
            if (current(ctx)) {
              const ids = restock ? [entry.product_id] : entry.body.items.map(i => i.product_id);
              device.uncertain = [...new Set([...device.uncertain,...ids.map(String)])];
              if (device.trusted) { const snapshot = await db.catalog(ctx.account); if (current(ctx)) device.snapshot = snapshot; }
              if (current(ctx)) notify(restock ? 'Restock recorded.' : `Sale recorded. Final total: ${money(data.total_cents)}.`);
            }
          }
          if (!current(ctx)) break;
        } else {
          requireCurrent(ctx);
          if (response.status === 401) {
            await lockWorkspace(ctx,'Your session ended. Sign in online as the same user and company to send saved transactions.');
            break;
          }
          const confirmed = await verified(ctx);
          if (confirmed.csrf_token !== session.csrf_token) break;
          const roleCanSell = restock ? ['owner','manager'].includes(confirmed.user.role) : ['owner','manager','staff'].includes(confirmed.user.role);
          if ([400,404,409].includes(response.status) || (response.status === 403 && !roleCanSell)) {
            await db.settle(ctx.account,entry.id,'block',(readableError(data?.error) || `The server could not record this transaction (HTTP ${response.status}).`) + (response.status === 409 ? ' Check this saved change and resolve it yourself.' : ''));
            signal('queue');
            break;
          } else {
            const retry = Number(response.headers.get('Retry-After'));
            device.retryAt = Date.now() + (retry > 0 ? Math.max(30000,Math.min(120000,retry * 1000)) : 30000);
            device.detail = 'The server has not confirmed the transaction. It is saved here and will be retried.';
            break;
          }
        }
        if (current(ctx)) await updateQueue(ctx);
      }
    } catch (error) {
      if (current(ctx)) {
        if (error.transport || error.status >= 500) connectionError(error);
        else { device.retryAt = Date.now() + 30000; device.detail = 'Sending could not be confirmed. Saved transactions will be retried. If this persists, reload or check browser storage.'; }
      }
    } finally {
      if (current(ctx)) {
        device.syncing = false;
        try { await updateQueue(ctx); } catch { device.detail = 'Unable to read the local queue. Check browser storage.'; renderSync(); }
        if (committed && current(ctx) && device.online) await refresh(['products','movements','sales']);
      }
    }
  };
  // FIFO across tabs requires a real cross-tab exclusive lock, not just UUID deduplication.
  if (!navigator.locks) { device.detail = 'This browser cannot send saved changes. Keep them on this device and contact your administrator.'; renderSync(); return; }
  let ran = false;
  syncing = navigator.locks.request(`stockroom-sync:${ctx.account}`, {ifAvailable:true}, lock => { if (lock) { ran = true; return run(); } })
    .catch(() => { if (current(ctx)) {device.detail = 'Sending saved transactions could not start. It will be retried.'; renderSync();} })
    .finally(() => { syncing = null; if (ran && current(ctx) && device.online && !device.retryAt && device.queue.length && device.queue[0].status !== 'blocked') setTimeout(() => void syncSales(), 0); });
  return syncing;
}
$('#queued-sales').addEventListener('click', event => {
  const button = event.target.closest('[data-discard]');
  if (!button) return;
  const ctx = context();
  confirmAction('Discard this blocked transaction?', 'This deletes the blocked entry from this browser and allows later transactions to proceed. If its outcome was uncertain, verify server history first: it might already have committed.', async () => {
    requireCurrent(ctx);
    const discarded = await db.entry(ctx.account,button.dataset.discard);
    if (!await db.settle(ctx.account,button.dataset.discard,'discard')) throw new Error('This transaction is no longer blocked. Refresh the queue.');
    if (discarded?.attempted) { const ids = discarded.type === 'restock' ? [discarded.product_id] : discarded.body.items.map(i => i.product_id); device.uncertain = [...new Set([...device.uncertain,...ids.map(String)])]; signal('catalog-invalid'); }
    signal('queue'); await updateQueue(ctx);
    if (current(ctx)) notify('Blocked transaction discarded from this device.');
    if (current(ctx)) { device.retryAt = 0; void syncSales(); }
  }, 'Discard transaction');
});
$('#csv-export').addEventListener('click', async () => {
  if (!device.online) return;
  const ctx = context();
  try {
    const session = await verified(ctx);
    const response = await request('/api/export.csv',{headers:syncHeaders(session.user)});
    if (!response.ok) throw httpError(response,await responseData(response));
    const blob = await response.blob();
    if ((await verified(ctx)).csrf_token !== session.csrf_token) throw stale();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a'); link.href = url; link.download = 'stocbay-inventory.csv'; link.click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
  } catch (error) { if (current(ctx)) notify(error.message); }
});
$('#sales-csv-export').addEventListener('click', async () => {
  if (!device.online) return;
  const ctx = context();
  try {
    const session = await verified(ctx);
    const response = await request('/api/sales/export.csv',{headers:syncHeaders(session.user)});
    if (!response.ok) throw httpError(response,await responseData(response));
    const blob = await response.blob();
    if ((await verified(ctx)).csrf_token !== session.csrf_token) throw stale();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a'); link.href = url; link.download = 'stocbay-sales.csv'; link.click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
  } catch (error) { if (current(ctx)) notify(error.message); }
});

let importFile = null, importPreview = null, expenseColumnMap = null;
function startImport(kind) {
  if (!device.online) return notify('Connect to import a spreadsheet.');
  if (device.queue.length) return notify('Sync or resolve saved changes on this device before importing.');
  const products = kind === 'products', expenses = kind === 'expenses';
  importFile = null; importPreview = null; expenseColumnMap = null;
  $('#import-form').reset();
  $('#import-kind').value = kind;
  $('#import-title').textContent = products ? 'Import products' : expenses ? 'Import expenses' : 'Import sales';
  $('#import-description').textContent = products
    ? 'Add new products and their opening stock to this business.'
    : expenses ? 'Add dated expenses from a CSV or Excel spreadsheet. Review the preview before importing.'
      : 'Add sales rows to confirmed history. Sales with the same sale_id become one sale.';
  $('#import-template').href = products ? '/import-templates/products-import.csv' : expenses ? '/import-templates/expenses-import.csv' : '/import-templates/sales-import.csv';
  $('#import-stock-option').hidden = products || expenses;
  $('#import-preview').hidden = true;
  $('#import-mapping').hidden = true;
  $('#import-mapping').replaceChildren();
  $('#import-summary').textContent = '';
  $('#import-errors').replaceChildren();
  $('#import-status').hidden = true;
  $('#import-preview-button').disabled = true;
  $('#import-submit').disabled = true;
  openDialog('import-dialog');
}
$('#product-import').addEventListener('click',()=>startImport('products'));
$('#sales-import').addEventListener('click',()=>startImport('sales'));
$('#expense-import').addEventListener('click',()=>startImport('expenses'));
$('#import-file').addEventListener('change',event=>{
  importFile = event.currentTarget.files?.[0] || null;
  importPreview = null;
  expenseColumnMap = null;
  $('#import-mapping').hidden = true;
  $('#import-mapping').replaceChildren();
  $('#import-preview').hidden = true;
  $('#import-submit').disabled = true;
  $('#import-preview-button').disabled = !importFile;
  $('#import-status').hidden = true;
});
async function uploadImport(action) {
  if (!importFile) throw new Error('Choose a spreadsheet first.');
  if (!device.online) throw new Error('Connect to import a spreadsheet.');
  if (device.queue.length) throw new Error('Sync or resolve saved changes on this device before importing.');
  const form = new FormData();
  form.append('kind',$('#import-kind').value);
  form.append('action',action);
  form.append('deduct_stock',$('#import-deduct-stock').checked ? '1' : '0');
  if ($('#import-kind').value === 'expenses' && expenseColumnMap) {
    for (const key of ['date','category','amount','note']) if (expenseColumnMap[key]) form.append(`map_${key}`,expenseColumnMap[key]);
    form.append('map_amount_mode',expenseColumnMap.amount_mode);
  }
  form.append('file',importFile,importFile.name);
  return api('/api/import',{method:'POST',body:form,timeout:120000});
}
function importPreviewReady() {
  if (!importFile) return false;
  if ($('#import-kind').value !== 'expenses' || $('#import-mapping').hidden) return true;
  return ['date','category','amount'].every(key=>Boolean($('#import-mapping').querySelector(`[name="map_${key}"]`)?.value));
}
$('#import-preview-button').addEventListener('click',async event=>{
  const button=event.currentTarget;button.disabled=true;setBusy(button,true,'Checking...');
  $('#import-status').hidden=true;$('#import-submit').disabled=true;$('#import-errors').replaceChildren();
  try {
    importPreview=await uploadImport('preview');
    if (importPreview.needs_mapping) {
      showExpenseColumnMapping(importPreview.columns || []);
      $('#import-preview').hidden = true;
      $('#import-submit').disabled = true;
      return;
    }
    $('#import-mapping').hidden = true;
    const kind=$('#import-kind').value, products=kind==='products', expenses=kind==='expenses';
    const count=products||expenses?importPreview.import_count:importPreview.sale_count;
    const label=products?'new products':expenses?'expenses':'sales';
    $('#import-summary').textContent=importPreview.duplicate_file
      ? `This exact file was already imported (${importPreview.count} ${products?'products':expenses?'expenses':'sales'}). It will not be added again.`
      : products
        ? `${number(count)} new products; ${number(importPreview.skipped_count)} existing SKUs skipped; ${number(importPreview.cost_update_count||0)} existing cost prices updated when supplied; ${number(importPreview.generated_sku_count)} SKUs generated for blank or repeated models; ${number(importPreview.consolidated_count)} duplicate rows combined; ${number(importPreview.missing_price_count)} selling prices left blank for later editing.`
        : expenses ? `${number(importPreview.row_count)} rows checked; ${number(count)} valid expenses totaling ${money(importPreview.total_cents)}${importPreview.errors?.length ? `; fix ${number(importPreview.errors.length)} rows below.` : '.'}`
          : `${number(count)} ${label} found across ${number(importPreview.row_count)} spreadsheet rows.`;
    for(const row of (importPreview.skipped_rows||[])){const item=document.createElement('li');item.textContent=`Row ${row.row_number}: SKU ${row.sku} already exists; product skipped${row.cost_price_update ? ', saved cost price will be updated' : ''}.`;$('#import-errors').append(item);}
    for(const row of (importPreview.generated_rows||[])){const item=document.createElement('li');item.textContent=`Row ${row.row_number}: generated SKU ${row.sku} because the model is blank or repeated.`;$('#import-errors').append(item);}
    for(const message of (importPreview.errors||[]).slice(0,20)){const item=document.createElement('li');item.textContent=message;$('#import-errors').append(item);}
    if((importPreview.errors||[]).length>20){const item=document.createElement('li');item.textContent='More row errors were found. Fix these and check the file again.';$('#import-errors').append(item);}
    $('#import-preview').hidden=false;
    $('#import-submit').disabled=!importPreview.can_import;
  } catch(error) { $('#import-status').textContent=error.message||'Could not check the spreadsheet.';$('#import-status').hidden=false; }
  finally { setBusy(button,false);button.disabled=!importPreviewReady(); }
});
function showExpenseColumnMapping(columns) {
  const panel=$('#import-mapping'); panel.replaceChildren(); panel.hidden=false;
  const heading=document.createElement('strong'); heading.textContent='Match your spreadsheet columns'; panel.append(heading);
  const intro=document.createElement('p'); intro.className='field-hint'; intro.textContent='Choose which of your headings contains each expense field. Your column names can be different.'; panel.append(intro);
  const choices=[['date','Expense date',true],['category','Category',true],['amount','Amount',true],['note','Note',false]];
  const normalized=value=>value.toLowerCase().replace(/[^a-z0-9]+/g,'_').replace(/^_|_$/g,'');
  const guesses={date:['date','spent_on','expense_date','transaction_date','transaction_day','day','date_of_expense'],category:['category','expense_category','expense_type','type','cost_type'],amount:['amount','amount_ngn','expense_amount','total','total_amount','value','cost'],note:['note','notes','memo','description','details','purpose','reason']};
  for(const [key,label,required] of choices){
    const field=document.createElement('label'); field.textContent=label+(required?' *':'');
    const select=document.createElement('select'); select.name=`map_${key}`; select.required=required;
    const empty=document.createElement('option');empty.value='';empty.textContent=required?'Choose a column':'No note column';select.append(empty);
    for(const column of columns){const option=document.createElement('option');option.value=column;option.textContent=column.replaceAll('_',' ');select.append(option);}
    const match=columns.find(column=>guesses[key].includes(normalized(column)));
    if(match)select.value=match;
    field.append(select);panel.append(field);
  }
  const modeField=document.createElement('label');modeField.textContent='Amount format';
  const mode=document.createElement('select');mode.name='map_amount_mode';
  mode.add(new Option('Currency amount (for example, 250.00)','currency'));
  mode.add(new Option('Integer minor units (for example, 25000 cents)','cents'));
  modeField.append(mode);panel.append(modeField);
  const amountSelect=panel.querySelector('[name="map_amount"]');
  const suggestMode=()=>{mode.value=/_cents$/.test(amountSelect.value)?'cents':'currency';};
  amountSelect.addEventListener('change',suggestMode);suggestMode();
  panel.querySelectorAll('select').forEach(select=>select.addEventListener('change',()=>{
    expenseColumnMap=Object.fromEntries(choices.map(([key])=>[key,panel.querySelector(`[name="map_${key}"]`).value]).filter(([,value])=>value));
    expenseColumnMap.amount_mode=mode.value;
    $('#import-preview-button').disabled=!importPreviewReady();
  }));
  expenseColumnMap=Object.fromEntries(choices.map(([key])=>[key,panel.querySelector(`[name="map_${key}"]`).value]).filter(([,value])=>value));
  expenseColumnMap.amount_mode=mode.value;
}
$('#import-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!importPreview?.can_import)return;
  const button=$('#import-submit');setBusy(button,true,'Importing...');$('#import-status').hidden=true;
  try {
    const result=await uploadImport('commit');
    $('#import-dialog').close();
    const kind=$('#import-kind').value, products=kind==='products', expenses=kind==='expenses';
    if(result.duplicate_file) notify('This spreadsheet was already imported; no duplicate records were added.');
    else if(products) notify(`${number(result.imported)} products imported; ${number(result.skipped||0)} existing products skipped; ${number(result.updated_costs||0)} cost prices updated; ${number(result.generated_skus||0)} SKUs generated.`);
    else if(expenses) notify(`${number(result.imported_expenses)} expenses imported.`);
    else notify(`${number(result.imported_sales)} sales imported${result.stock_deducted?' and stock reduced.':' as history; stock unchanged.'}`);
    if(expenses) await window.StocbayExpenses?.reload();
    else { const keys=products?['products','movements']:['sales',...(result.stock_deducted?['products','movements']:[])]; await refresh(keys); }
  } catch(error) { $('#import-status').textContent=error.message||'Could not import this spreadsheet.';$('#import-status').hidden=false; }
  finally { setBusy(button,false);button.disabled=!importPreview?.can_import; }
});

let editor, nextSaleProduct = null;
function saleOptions() {
  return `<option value="">Choose a product</option>${estimatedProducts().map(p => `<option value="${esc(p.id)}" ${p.price_cents == null && (p.effective_wholesale_price_cents ?? p.calculated_wholesale_price_cents) == null ? 'disabled title="Add a selling price or wholesale price before recording sales"' : ''}>${esc(p.name)} · ${esc(p.sku)} (${p.quantity === null ? 'unknown' : number(p.quantity)} estimated${p.price_cents == null ? ', price needed' : ''})</option>`).join('')}`;
}
function salePriceOptions(product,selected='retail') {
  const wholesale=product?.effective_wholesale_price_cents ?? product?.calculated_wholesale_price_cents;
  return `<option value="retail" ${selected==='retail'?'selected':''} ${product?.price_cents == null && selected!=='retail' ? 'disabled' : ''}>Retail${product?.price_cents == null ? ' · price unavailable' : ` · ${money(product.price_cents)}`}</option><option value="wholesale" ${selected==='wholesale'?'selected':''} ${wholesale == null && selected!=='wholesale' ? 'disabled title="Add a cost price or wholesale price first"' : ''}>Wholesale${wholesale == null ? ' · price unavailable' : ` · ${money(wholesale)}`}</option>`;
}
function renderSalesProductSearch() {
  const input=$('#sale-product-search'),results=$('#sales-product-results');
  if(!input||!results)return;
  input.closest('.sales-product-picker').hidden=!canSell();
  const query=input.value.trim().toLowerCase();
  if(!query){results.hidden=true;results.replaceChildren();input.setAttribute('aria-expanded','false');return;}
  const matches=estimatedProducts().filter(product=>`${product.name} ${product.sku} ${product.category||''}`.toLowerCase().includes(query)).slice(0,8);
  results.innerHTML=matches.length?matches.map(product=>`<button type="button" class="sales-product-result" role="option" aria-selected="false" data-sales-product-id="${esc(product.id)}"><span><strong>${esc(product.name)}</strong><small>${esc(product.sku)} · ${product.quantity===null?'Stock unknown':`${number(product.quantity)} in stock`}</small></span><span>${costMoney(product.price_cents)}</span></button>`).join(''):'<div class="sales-product-no-results">No matching products.</div>';
  results.hidden=false;input.setAttribute('aria-expanded','true');
}
function baseSalePrice(row,product=findById(state.products,$('.sale-product',row)?.value)) {
  return $('.sale-price-type',row)?.value==='wholesale'
    ? (product?.effective_wholesale_price_cents ?? product?.calculated_wholesale_price_cents ?? product?.wholesale_price_cents)
    : product?.price_cents;
}
function priceInputValue(cents) {
  return cents == null ? '' : `${Math.floor(cents/100)}.${String(cents%100).padStart(2,'0')}`;
}
function saleSoldPriceCents(row) {
  const value=$('.sale-sold-price',row)?.dataset.cents;
  return value && /^\d+$/.test(value) ? Number(value) : null;
}
function syncSaleSoldPriceFromDiscount(row) {
  const base=baseSalePrice(row),discountInput=$('.sale-discount',row),discount=parsePrice(discountInput?.value||'0');
  const display=$('.sale-sold-price',row);
  if(!discountInput||!display)return;
  discountInput.setCustomValidity('');
  display.dataset.cents='';
  if(!Number.isSafeInteger(base)) { display.textContent='—'; return updateSaleTotal(); }
  if(!Number.isSafeInteger(discount)||discount<0||discount>base){
    discountInput.setCustomValidity('Discount cannot exceed the selected price.');
    display.textContent='—';
  } else {
    display.dataset.cents=String(base-discount);
    display.textContent=priceInputValue(base-discount);
  }
  updateSaleTotal();
}
function updateSaleNoteRequirement() {
  const discounted=$$('.sale-row',$('#sale-items')).some(row=>{
    const base=baseSalePrice(row),sold=saleSoldPriceCents(row);
    return Number.isSafeInteger(base)&&Number.isSafeInteger(sold)&&sold<base;
  });
  const note=$('#sale-form').elements.note;
  note.required=discounted;
  $('#sale-note-requirement').textContent=discounted?'Required for discount':'Optional';
  $('#sale-note-hint').textContent=discounted
    ? 'A note is required to explain the discounted price.'
    : 'A note is required if you sell below the selected retail or wholesale price.';
  $('#sale-note-hint').classList.toggle('sale-discount-hint',discounted);
}
function updateSalePriceType(row) {
  const select=$('.sale-price-type',row), product=findById(state.products,$('.sale-product',row).value), previous=select.value || 'retail';
  select.innerHTML=salePriceOptions(product,previous);
}
function refreshSaleCatalog() {
  if (!$('#sale-dialog').open) return;
  let changed = false;
  for (const row of $$('.sale-row', $('#sale-items'))) {
    const select = $('.sale-product',row), selected = select.value;
    const product = findById(state.products,selected);
    select.innerHTML = saleOptions();
    if (selected && sameProduct(product,row.dataset.productToken)) select.value = selected;
    else if (selected) { select.value = ''; row.dataset.unresolved = '1'; changed = true; }
    updateSalePriceType(row);
    syncSaleSoldPriceFromDiscount(row);
    updateSaleStock(row);
  }
  updateSaleTotal();
  if (changed || $$('.sale-row', $('#sale-items')).some(row => row.dataset.unresolved)) $('#draft-status').textContent = 'Draft preserved. The product list changed; choose changed or missing products again before saving.';
}
function addSaleRow(line = {}) {
  const container = $('#sale-items');
  if (container.children.length >= 100) { notify('A sale can have up to 100 products.'); return false; }
  const row = document.createElement('div'); row.className = 'sale-row';
  const index = Math.random().toString(36).slice(2);
  row.innerHTML = `<div class="sale-product-row"><label class="sale-product-label" for="sale-product-${index}">Product<select id="sale-product-${index}" class="sale-product" required>${saleOptions()}</select></label><button type="button" class="icon-button remove-line" aria-label="Remove product">×</button></div><div class="sale-line-fields"><label class="sale-price-type-label" for="sale-price-type-${index}">Price type<select id="sale-price-type-${index}" class="sale-price-type">${salePriceOptions(null,line.price_type || 'retail')}</select></label><label class="sale-sold-price-label">Sold price / item<output class="sale-sold-price" aria-live="polite">—</output></label><label class="sale-discount-label" for="sale-discount-${index}">Discount / item<input id="sale-discount-${index}" class="sale-discount" type="number" min="0" max="10000000" step="0.01" value="0.00" placeholder="0.00"><span class="field-hint">Calculated from price and discount</span></label><label class="sale-qty-label" for="sale-qty-${index}">Quantity<input id="sale-qty-${index}" class="sale-qty" type="number" min="1" max="1000000000" step="1" value="1" required><span class="sale-stock-message" role="status" aria-live="polite"></span></label></div>`;
  const select = $('.sale-product',row);
  const product = findById(state.products,line.product);
  if (line.product && sameProduct(product,line.product_token)) {
    select.value = line.product; row.dataset.productToken = line.product_token;
  } else if (line.product) {
    // Never attach a restored selection to the current occupant of an old ID.
    row.dataset.unresolved = '1';
    if (!validProductToken(line.product_token)) row.dataset.legacy = '1';
    select.value = '';
  }
  $('.sale-qty',row).value = line.quantity ?? '1';
  container.append(row);
  updateSalePriceType(row);
  const base=baseSalePrice(row,product),savedSold=parsePrice(line.sold_price ?? '');
  if(Number.isSafeInteger(base)&&Number.isSafeInteger(savedSold)&&savedSold<=base) $('.sale-discount',row).value=priceInputValue(base-savedSold);
  syncSaleSoldPriceFromDiscount(row);
  updateSaleStock(row);
  return true;
}
function updateSaleStock(row) {
  if (!row) return true;
  const product = findById(estimatedProducts(),$('.sale-product',row).value), input = $('.sale-qty',row), message = $('.sale-stock-message',row);
  input.setCustomValidity(''); message.textContent = '';
  if (!product || product.quantity === null) { input.max = '1000000000'; return true; }
  input.max = String(Math.max(0,product.quantity));
  if (Number(input.value) > product.quantity) {
    const available = number(product.quantity);
    const text = product.quantity === 0 ? 'No stock remaining. Restock before selling.' : `Only ${available} in stock. Restock before selling more.`;
    input.setCustomValidity(text); message.textContent = text; return false;
  }
  return true;
}
function updateSaleTotal() {
  let total = 0, missing = false;
  $$('.sale-row', $('#sale-items')).forEach(row => {
    const product = findById(state.products,$('.sale-product',row).value);
    const qty = Number($('.sale-qty',row).value);
    const price=saleSoldPriceCents(row);
    if (!sameProduct(product,row.dataset.productToken) || !Number.isSafeInteger(price) || price<0) missing = true;
    else if (qty > 0 && Number.isFinite(qty)) total += price * qty;
  });
  $('#sale-total').textContent = missing ? 'Unknown' : money(total);
  updateSaleNoteRequirement();
}
function saveDraft() {
  updateSaleTotal();
  const edit = editor;
  if (!edit || !current(edit.ctx) || edit.submitting) return;
  const rows = $$('.sale-row', $('#sale-items'));
  if ((edit.legacy && (!device.online || !device.verifiedCatalog)) || rows.some(row => row.dataset.unresolved || ($('.sale-product',row).value && !sameProduct(findById(state.products,$('.sale-product',row).value),row.dataset.productToken)))) {
    $('#draft-status').textContent = 'Draft preserved. Reconnect and update the product list, then choose changed or missing products again before saving.';
    return;
  }
  const cart = {lines:rows.map(row => ({product:$('.sale-product',row).value,product_token:row.dataset.productToken || '',quantity:$('.sale-qty',row).value,price_type:$('.sale-price-type',row).value || 'retail',sold_price:priceInputValue(saleSoldPriceCents(row))})), note:$('#sale-form').elements.note.value};
  const seq = ++edit.seq;
  $('#draft-status').textContent = 'Saving draft on this device…';
  edit.tail = edit.tail.then(async () => {
    if (!current(edit.ctx)) return;
    edit.version = await db.writeDraft(edit.ctx.account,edit.version,cart);
    edit.legacy = false; edit.error = null;
    if (editor === edit && edit.seq === seq) $('#draft-status').textContent = 'Draft saved on this device. Not yet queued.';
  }).catch(error => {
    edit.error = error;
    if (editor === edit && edit.seq === seq) $('#draft-status').textContent = `Draft not saved. ${error.message || 'Check browser storage.'}`;
  });
}
$('#new-sale').addEventListener('click', async () => {
  const ctx = context();
  const requestedProduct=nextSaleProduct;
  nextSaleProduct=null;
  const previous = editor;
  if (!device.storage || !canSell() || previous?.opening || previous?.submitting) return;
  const edit = {ctx, opening:true, submitting:false, version:0, seq:0, tail:Promise.resolve(), error:null, pendingSale:null};
  editor = edit;
  try {
    await previous?.tail;
    if (!current(ctx) || editor !== edit) return;
    const saved = await db.draft(ctx.account);
    if (!current(ctx) || editor !== edit) return;
    const cart = saved?.cart;
    edit.version = saved?.version || 0;
    edit.legacy = Boolean(cart?.lines?.some(line => line.product && !validProductToken(line.product_token)));
    if (!cart && !state.products.length) return notify(device.productsReady ? 'No products are available in the product list.' : 'Connect to load the product list before recording a sale.');
    const form = $('#sale-form'); form.reset(); $('#sale-items').replaceChildren(); $('#sale-edit-pane').hidden=false; $('#sale-review-pane').hidden=true; $('#sale-edit-actions').hidden=false; $('#sale-review-actions').hidden=true; $('#sale-dialog-title').textContent='Record a sale'; $('#sale-confirm-check').checked=false; $('#confirm-sale').disabled=true; edit.pendingSale=null;
    const lines=cart?.lines?.length?cart.lines.map(line=>({...line})):[{}];
    if(requestedProduct){
      const product=findById(state.products,requestedProduct.id);
      if(!sameProduct(product,requestedProduct.token))return notify('That product changed. Refresh the product list and try again.');
      if(lines.some(line=>String(line.product)===String(product.id)))notify('That product is already in the saved sale draft.');
      else{
        const emptyLine=lines.findIndex(line=>!line.product);
        const newLine={product:String(product.id),product_token:product.product_token,quantity:'1',price_type:'retail'};
        if(emptyLine>=0)lines[emptyLine]=newLine;else lines.push(newLine);
      }
    }
    for (const line of lines) addSaleRow(line);
    form.elements.note.value = cart?.note || '';
    updateSaleTotal();
    $('#draft-status').textContent = $$('.sale-row',form).some(row => row.dataset.unresolved) ? 'Draft preserved. Reconnect and update the product list, then choose changed or missing products again before saving.' : cart ? 'Saved draft restored from this device.' : 'Changes are saved on this device as you edit.';
    openDialog('sale-dialog');
  } catch (error) { if (current(ctx)) notify(`The local draft could not be opened. ${error.message || 'Check browser storage.'}`); }
  finally { edit.opening = false; }
});
$('#add-sale-item').addEventListener('click', () => { if (addSaleRow()) saveDraft(); });
$('#sale-items').addEventListener('click',event => {
  const button = event.target.closest('.remove-line'); if (!button) return;
  if ($('#sale-items').children.length === 1) return notify('A sale needs at least one product.');
  button.closest('.sale-row').remove(); saveDraft();
});
$('#sale-form').addEventListener('input', event => { if (event.target.matches('[name="note"]')) { updateSaleNoteRequirement(); saveDraft(); } });
$('#sale-product-search').addEventListener('input',renderSalesProductSearch);
$('#sale-product-search').addEventListener('keydown',event=>{if(event.key==='Escape'){event.currentTarget.value='';renderSalesProductSearch();}});
$('#sales-product-results').addEventListener('click',event=>{
  const button=event.target.closest('[data-sales-product-id]');
  if(!button)return;
  const product=findById(state.products,button.dataset.salesProductId);
  if(!product)return notify('That product is no longer available. Refresh the product list and try again.');
  if($('#new-sale').disabled)return notify('Connect or enable offline access before starting a sale.');
  nextSaleProduct={id:String(product.id),token:product.product_token};
  $('#sale-product-search').value='';renderSalesProductSearch();$('#new-sale').click();
});
document.addEventListener('click',event=>{if(!event.target.closest('.sales-product-picker')){const input=$('#sale-product-search');if(input&&input.value){input.value='';renderSalesProductSearch();}}});
$('#sale-items').addEventListener('change', event => {
  const priceType=event.target.closest('.sale-price-type');
  if(priceType){const row=priceType.closest('.sale-row');$('.sale-discount',row).value='0.00';syncSaleSoldPriceFromDiscount(row);saveDraft();return;}
  const select = event.target.closest('.sale-product'); if (!select) return;
  const row = select.closest('.sale-row'), product = findById(state.products,select.value);
  if (row.dataset.legacy && (!device.online || !device.verifiedCatalog)) {
    select.value = ''; $('#draft-status').textContent = 'Draft preserved. Reconnect and update the product list before choosing this product again.'; return;
  }
  if (select.value && !validProductToken(product?.product_token)) {
    select.value = ''; $('#draft-status').textContent = catalogNeeded; return;
  }
  row.dataset.productToken = product?.product_token || '';
  if (select.value) { delete row.dataset.unresolved; delete row.dataset.legacy; }
  updateSalePriceType(row);
  $('.sale-discount',row).value='0.00';
  syncSaleSoldPriceFromDiscount(row);
  updateSaleStock(row);
  updateSaleTotal();
  saveDraft();
});
$('#sale-items').addEventListener('input',event=>{
  const quantity=event.target.closest('.sale-qty');
  if(quantity) updateSaleStock(quantity.closest('.sale-row'));
  const discountInput=event.target.closest('.sale-discount');
  if(discountInput)syncSaleSoldPriceFromDiscount(discountInput.closest('.sale-row'));
  if(quantity||discountInput){updateSaleTotal();saveDraft();}
});
$('#sale-dialog').addEventListener('cancel',event => { if (editor?.submitting) event.preventDefault(); });
function showSaleReview(edit,items,snapshots,note){
  const total=items.reduce((sum,line)=>sum+line.unit_price_cents*line.quantity,0);
  $('#sale-review-items').innerHTML=items.map((line,index)=>{
    const product=findById(state.products,line.product_id),snapshot=snapshots[index]||{};
    const original=snapshot.original_price_cents,reference=snapshot.reference_price_cents;
    const discount=Number.isSafeInteger(reference)?(reference-line.unit_price_cents)*line.quantity:null;
    const lineTotal=money(line.unit_price_cents*line.quantity);
    return `<article class="sale-review-item"><div><strong>${number(line.quantity)} &times; ${esc(snapshot.name||product?.name||'Product')}</strong><small>${esc(snapshot.sku||product?.sku||'')} | Sold at ${money(line.unit_price_cents)} each | Reference ${reference==null?'Unknown':`${money(reference)} each`} | Discount ${discount==null?'Unknown':money(discount)} | Original retail ${original==null?'Unknown':`${money(original)} each`}</small></div><strong class="sale-review-line-total">${lineTotal}</strong></article>`;
  }).join('');
  $('#sale-review-total').textContent=money(total);
  const noteBox=$('#sale-review-note');noteBox.hidden=!note;noteBox.textContent=note?`Note: ${note}`:'';
  $('#sale-edit-pane').hidden=true;$('#sale-review-pane').hidden=false;$('#sale-edit-actions').hidden=true;$('#sale-review-actions').hidden=false;
  $('#sale-dialog-title').textContent='Review sale';$('#sale-confirm-check').checked=false;$('#confirm-sale').disabled=true;
  formError($('#sale-form'));
}
function returnToSaleEdit(){
  const form=$('#sale-form');formError(form);$('#sale-edit-pane').hidden=false;$('#sale-review-pane').hidden=true;$('#sale-edit-actions').hidden=false;$('#sale-review-actions').hidden=true;$('#sale-dialog-title').textContent='Record a sale';$('#sale-confirm-check').checked=false;$('#confirm-sale').disabled=true;
}
$('#sale-form').addEventListener('submit', async event => {
  event.preventDefault();
  const edit=editor,form=event.currentTarget;
  if(!edit||!current(edit.ctx)||edit.submitting||!canSell())return;
  if(!device.storage)return formError(form,'Device storage is unavailable. Nothing was sent.');
  if(!device.online&&!device.trusted)return formError(form,'Connect to queue this sale or enable offline access when you’re back online.');
  if($$('.sale-row',form).some(row=>row.dataset.unresolved))return formError(form,'Product changed or is missing. Reconnect, update the product list, and choose each product again.');
  if(edit.legacy&&(!device.online||!device.verifiedCatalog))return formError(form,'Reconnect and update the product list before saving this old draft.');
  const stockValid=$$('.sale-row',form).map(updateSaleStock).every(Boolean);
  if(!stockValid||!form.reportValidity())return;
  const items=[],snapshots=[],seen=new Set();
  for(const row of $$('.sale-row',form)){
    const productId=Number($('.sale-product',row).value),quantity=Number($('.sale-qty',row).value);
    if(!findById(state.products,productId)||!Number.isSafeInteger(productId)||!Number.isSafeInteger(quantity)||quantity<1||quantity>1000000000)return formError(form,'Choose a currently listed product and a valid quantity for each line.');
    const product=findById(state.products,productId);
    if(!validProductToken(row.dataset.productToken))return formError(form,catalogNeeded);
    if(!sameProduct(product,row.dataset.productToken))return formError(form,'Product changed - manually select the product again.');
    if(seen.has(productId))return formError(form,'Each product can appear only once. Adjust its quantity instead.');
    const priceType=$('.sale-price-type',row).value||'retail';
    if(priceType==='wholesale'&&(product.wholesale_price_cents??product.effective_wholesale_price_cents??product.calculated_wholesale_price_cents)==null)return formError(form,'Set a cost price or wholesale price before recording a wholesale sale.');
    if(priceType==='retail'&&product.price_cents==null)return formError(form,'Add a selling price before recording a retail sale.');
    const soldPrice=saleSoldPriceCents(row),basePrice=baseSalePrice(row,product);
    if(!Number.isSafeInteger(soldPrice)||soldPrice<0||soldPrice>1000000000)return formError(form,'Enter a valid sold price per item.');
    if(soldPrice>basePrice)return formError(form,'Sold price cannot be higher than the selected retail or wholesale price.');
    seen.add(productId);items.push({product_id:productId,quantity,price_type:priceType,unit_price_cents:soldPrice,product_token:row.dataset.productToken});snapshots.push({name:product.name,sku:product.sku,original_price_cents:product.price_cents,reference_price_cents:basePrice,price_type:priceType});
  }
  if(!items.length)return formError(form,'Add at least one product.');
  const note=form.elements.note.value.trim();
  if(items.some((line,index)=>line.unit_price_cents<baseSalePrice($$('.sale-row',form)[index]))&&!note)return formError(form,'Add a note explaining the discount before reviewing this sale.');
  edit.pendingSale={items,snapshots,note};
  showSaleReview(edit,items,snapshots,note);
});
$('#sale-confirm-check').addEventListener('change',event=>{$('#confirm-sale').disabled=!event.currentTarget.checked;});
$('#sale-back-to-edit').addEventListener('click',()=>{if(!editor?.submitting)returnToSaleEdit();});
$('#confirm-sale').addEventListener('click',async()=>{
  const edit=editor,form=$('#sale-form'),sale=edit?.pendingSale;
  if(!edit||!sale||!$('#sale-confirm-check').checked||!current(edit.ctx)||edit.submitting||!canSell())return;
  if(!device.storage)return formError(form,'Device storage is unavailable. Nothing was sent.');
  if(!device.online&&!device.trusted)return formError(form,'Connect to queue this sale or enable offline access when you’re back online.');
  for(const line of sale.items){
    const product=findById(estimatedProducts(),line.product_id);
    if(!sameProduct(findById(state.products,line.product_id),line.product_token))return formError(form,'A product changed while reviewing. Go back and choose it again.');
    if(product?.quantity!==null&&product?.quantity!==undefined&&line.quantity>product.quantity){
      return formError(form,product.quantity===0?'This product is out of stock. Restock it before saving the sale.':`Only ${number(product.quantity)} in stock. Restock before selling more.`);
    }
  }
  edit.submitting=true;form.inert=true;formError(form);$('#draft-status').textContent='Saving sale…';setBusy($('#confirm-sale'),true,'Saving…');
  try{
    await edit.tail;requireCurrent(edit.ctx);
    const id=db.uuid();
    edit.version=await queueWrite(edit.ctx,()=>db.writeDraft(edit.ctx.account,edit.version,null,{id,type:'sale',at:Date.now(),status:'pending',item_snapshots:sale.snapshots,body:{items:sale.items,note:sale.note,client_sale_id:id}}));
  }catch(error){
    if(current(edit.ctx))formError(form,`Sale not saved or sent. ${error.message||'Check browser storage.'}`);
    return;
  }finally{edit.submitting=false;form.inert=false;setBusy($('#confirm-sale'),false);}
  edit.pendingSale=null;signal('queue');if(!current(edit.ctx))return;
  $('#sale-dialog').close();notify('Sale saved on this device. It is not recorded until the server confirms.');
  try{await updateQueue(edit.ctx);}catch{if(current(edit.ctx)){device.detail='The sale was saved, but the queue could not be read. Reload or check browser storage.';renderSync();}}
  if(current(edit.ctx))void syncSales();
});

let checking;
function checkConnection({reload = false} = {}) {
  if (!state.session || checking) return checking;
  const ctx = context();
  checking = (async () => {
    try {
      if (device.storage) await updateQueue(ctx).catch(() => {});
      await verified(ctx);
      const reconnecting = !device.online;
      device.online = true; device.detail = '';
      updateWorkspace();
      if (reconnecting || reload || !device.productsReady) await refresh(['products','movements','sales',...(isOwner()?['users']:[])]);
      if (current(ctx)) void syncSales();
    } catch (error) { if (current(ctx)) connectionError(error); }
  })().finally(() => { checking = null; });
  return checking;
}
$('#sync-now').addEventListener('click', () => { device.retryAt = 0; void checkConnection({reload:true}); });
$('#trust-device').addEventListener('click', async () => {
  if (!device.online || !device.storage || !(await StocbayUI.confirm({ title: 'Turn on offline access?', message: 'Only do this in a private browser profile.', points: ['This browser can show a saved product list.', 'Sales and permitted restocks work without signing in again.', 'Anyone who can open this profile could see those details.', 'Browser storage may be cleared or lost.'], confirmLabel: 'Turn on', tone: 'info' }))) return;
  const ctx = context(); const button = $('#trust-device'); button.disabled = true;
  try {
    const session = await verified(ctx);
    await db.trust(session.user);
    if (!current(ctx)) { await db.forget(ctx.account); return; }
    if ((await verified(ctx)).csrf_token !== session.csrf_token) { await db.forget(ctx.account); throw stale(); }
    device.trusted = true;
    try { localStorage.removeItem('stockroom-offline-disabled'); } catch { /* storage can be blocked */ }
    if (navigator.storage?.persist) void navigator.storage.persist().catch(() => {});
    await refresh(['products']);
    renderSync();
  } catch (error) {
    if (!device.trusted || !current(ctx)) await db.forget(ctx.account).catch(() => {});
    if (current(ctx)) notify(error.message || 'Could not enable offline access.');
  } finally { button.disabled = false; }
});
$('#untrust-device').addEventListener('click', async () => {
  if (!device.online) { StocbayUI.toast('Reconnect to turn off offline access.', 'warning'); return; }
  const waiting = device.queue.length;
  const points = ['Sales and restocks will need a connection again.', 'You stay signed in while you are online.'];
  if (waiting) points.unshift(`${waiting} unsent ${waiting === 1 ? 'transaction stays' : 'transactions stay'} saved and will sync when you are online.`);
  const confirmed = await StocbayUI.confirm({ title: 'Turn off offline access?', message: 'This browser will stop keeping a saved product list.', points, confirmLabel: 'Turn off', tone: 'warning' });
  if (!confirmed) return;
  const ctx = context(); const button = $('#untrust-device'); button.disabled = true;
  try {
    await verified(ctx); // proves we are really online and still signed in
    await db.forget(ctx.account); // clears the saved product list only, so queued sales are kept
    if (!current(ctx)) return;
    device.trusted = false; device.snapshot = null;
    try { localStorage.setItem('stockroom-offline-disabled', '1'); } catch { /* the saved hint is already cleared */ }
    signal('offline-off');
    renderAll();
    notify('Offline access is off. This browser no longer keeps a saved product list.');
  } catch (error) {
    if (current(ctx)) notify(error.transport ? 'Could not turn off offline access. Check your connection and try again.' : (error.message || 'Could not turn off offline access.'));
  } finally { button.disabled = !device.online; }
});
const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('stockroom-device') : null;
function signal(kind) {
  if (channel) channel.postMessage(kind);
  else { try { localStorage.setItem('stockroom-device-event',`${kind}:${Date.now()}:${Math.random()}`); } catch { /* browser storage unavailable */ } }
}
function onSignal(kind) {
  if (kind === 'catalog-invalid' && state.session) { device.uncertain = state.products.map(p => String(p.id)); renderAll(); if (device.online) void refresh(['products']); }
  if (kind === 'queue' && state.session && device.storage) void updateQueue(context()).catch(() => {});
  if (kind === 'offline-off' && state.session) { device.trusted = false; device.snapshot = null; renderAll(); }
  if (kind === 'account' && state.session) showAuth('The workspace or offline access changed in another tab. Sign in online to continue.');
}
if (channel) channel.addEventListener('message',event => onSignal(event.data));
else window.addEventListener('storage',event => { if (event.key === 'stockroom-device-event') onSignal(event.newValue?.split(':')[0]); });
window.addEventListener('online', () => void checkConnection());
window.addEventListener('offline', () => { if (state.session) { device.detail = 'Connection lost.'; markOffline(); updateWorkspace(); } });
window.addEventListener('focus', () => void checkConnection());
window.addEventListener('pageshow', event => { if (event.persisted && state.session) { showAuth('Sign in online to reopen this workspace after browser navigation.'); void init(); } });
document.addEventListener('visibilitychange', () => { if (!document.hidden) void checkConnection(); });
setInterval(() => { if (state.session) void checkConnection(); },30000);
async function init() {
  let session;
  try { session = await onlineSession(); }
  catch (error) {
    if (error.transport || error.status >= 500) {
      try {
        let allowed = true;
        try { allowed = localStorage.getItem('stockroom-offline-disabled') !== '1'; } catch { /* IDB still controls the hint */ }
        const hint = allowed && await db.hint();
        if (hint) return showWorkspace({authenticated:true,user:hint},false);
      } catch { /* do not open offline without a readable, explicitly trusted hint */ }
    }
    return showAuth('Couldn’t verify your session. Connect to Stocbay and sign in.');
  }
  if (accountOf(session)) return showWorkspace(session,true);
  const requested=location.hash.slice(1);
  if(requested==='login'||requested==='register')showAuth('',requested);
  else if(requested==='landing-workflow'||requested==='landing-pricing'||!requested){showLanding();void loadPublicPricing();if(requested)requestAnimationFrame(()=>document.getElementById(requested)?.scrollIntoView());}
  else showAuth('Sign in to open your workspace and continue.', 'login');
  try { await db.forget(); } catch { /* no verified local account is shown */ }
}
// Report data stays in memory and is cleared on a workspace/connection change.
const reportTypes = {'summary':'Sales summary', 'products':'Sales by product', 'top-sellers':'Top sellers', 'low-stock':'Low stock', 'expenses':'Expenses'};
const reportPeriods = {day:'Today', '3days':'Last 3 days', week:'This week', month:'This month', year:'This year'};
const selectedReport = () => $('#report-type').value;
const selectedReportPeriod = () => selectedReport() === 'low-stock' ? 'stock' : $('#report-period').value;
const reportPlaceholder = '<div class="rpt-placeholder"><strong>No report yet</strong><p>Choose a report and select Create report.</p></div>';
function reportError(message = '') {
  const error = $('#report-error'); error.textContent = message; error.hidden = !message;
}
function clearReport() {
  reportGeneration++; reportData = null; reportBusy = '';
  $('#report-output').innerHTML = reportPlaceholder;
  $('#report-status').textContent = '';
  reportError(); renderReportControls();
}
function renderReportControls() {
  const generate = $('#generate-report'), print = $('#print-report'), exportButton = $('#export-report');
  generate.disabled = !device.online || !canReport() || device.syncing || Boolean(reportBusy);
  generate.textContent = reportBusy === 'create' ? 'Creating…' : reportData ? 'Refresh report' : 'Create report';
  print.disabled = !device.online || !canReport() || !reportData || Boolean(reportBusy);
  exportButton.disabled = !canReport() || !reportData || Boolean(reportBusy);
  print.textContent = reportBusy === 'print' ? 'Preparing…' : 'Print / Save PDF';
  const expenseOption = $('#report-type-expenses'); expenseOption.hidden = expenseOption.disabled = !expensesOn();
  if (!expensesOn() && selectedReport() === 'expenses') $('#report-type').value = 'summary';
  const stockOnly = selectedReport() === 'low-stock';
  $('#report-period-field').hidden = stockOnly;
  $('#report-period').disabled = stockOnly;
  const offline = $('#report-connection');
  offline.textContent = device.online ? '' : 'Connect to create or print a report.';
  offline.hidden = device.online;
  const blocked = device.queue.filter(entry => entry.status === 'blocked').length;
  const pending = device.queue.length - blocked;
  const queue = $('#report-queue');
  queue.textContent = !device.storage ? 'This device couldn’t check for unsynced changes.' : device.queue.length
    ? `Not in a new report: ${[pending ? `${pending} pending` : '', blocked ? `${blocked} blocked` : ''].filter(Boolean).join(', ')} on this device. Sync before creating a report.` : '';
  queue.hidden = !queue.textContent;
}
const reportNumber = value => Number.isSafeInteger(value) ? number(value) : '—';
const reportMoney = value => value == null ? 'Unknown' : money(value);
function reportDate(value, zone) {
  const d = new Date(value);
  if (!Number.isFinite(d.getTime())) return 'Unavailable';
  try {
    return new Intl.DateTimeFormat('en-GB', {timeZone:zone, day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'}).format(d);
  } catch { return String(value); }
}
const reportProduct = row => `<strong>${esc(row.name)}</strong><small>${esc(row.sku || 'No code')}</small>`;
const reportProfit = value => value == null ? 'Unknown' : value < 0 ? `<span class="rpt-loss">${reportMoney(value)}</span>` : reportMoney(value);
function reportTable(title, rows, columns, {empty = 'No sales in this period.', totals = null, wide = false} = {}) {
  if (!rows.length) return `<p class="rpt-empty">${empty}</p>`;
  const cells = values => columns.map(([label], index) => `<td role="cell" class="${index ? 'numeric' : 'rpt-product'}">${index ? `<span aria-hidden="true" class="rpt-cell-label">${label}</span>` : ''}<span>${values[index]}</span></td>`).join('');
  return `<div class="rpt-table-box"><table class="rpt-table${wide ? ' rpt-table-wide' : ''}" role="table" aria-label="${title}">
    <thead role="rowgroup"><tr role="row">${columns.map(([label], index) => `<th role="columnheader" scope="col" class="${index ? 'numeric' : ''}">${label}</th>`).join('')}</tr></thead>
    <tbody role="rowgroup">${rows.map((row, i) => `<tr role="row">${cells(columns.map(([, format]) => format(row, i)))}</tr>`).join('')}</tbody>
    ${totals ? `<tfoot role="rowgroup"><tr role="row">${cells(totals)}</tr></tfoot>` : ''}
  </table></div>`;
}
function rptHeader(data, type) {
  const stamp = value => `<time datetime="${esc(value)}">${esc(reportDate(value, data.timezone))}</time>`;
  return `<header class="rpt-header">
    <div><p class="rpt-business">${esc(data.company_name)}</p><h2>${reportTypes[type]}</h2></div>
    <dl class="rpt-dates">${type === 'low-stock' ? `<div><dt>Stock as of</dt><dd>${stamp(data.generated_at)}</dd></div>` :
      `<div><dt>From</dt><dd>${stamp(data.start)}</dd></div><div><dt>Through</dt><dd>${stamp(data.end)}</dd></div>`}
      <div><dt>Time zone</dt><dd>${esc(data.timezone)}</dd></div>
    </dl>
  </header>`;
}
function reportStats(entries, css = '') {
  return `<dl class="rpt-stats ${css}">${entries.map(([label, value]) => `<div><dt>${label}</dt><dd>${value}</dd></div>`).join('')}</dl>`;
}
function reportNotes(data, profitability) {
  const notes = [];
  if (profitability) {
    if (data.unknown_cost_units > 0) notes.push(`Cost is missing for ${reportNumber(data.unknown_cost_units)} sold items. Total cost and gross profit are unknown.`);
    if (data.unknown_discount_units > 0) notes.push(`Discount details are missing for ${reportNumber(data.unknown_discount_units)} sold items. Net sales are still shown.`);
    notes.push('Gross profit is net sales minus the cost of items sold. It excludes other business expenses.');
  }
  return notes.map(note => `<p class="rpt-note">${note}</p>`).join('');
}
function displayReport(data, type) {
  if (type === 'expenses') { $('#report-output').innerHTML = window.StocbayExpenses.documentHtml(data); return; }
  const num = reportNumber, cash = reportMoney;
  const section = (title, content) => `<section class="rpt-section"><h3>${title}</h3>${content}</section>`;
  const products = ['Product', reportProduct];
  const units = ['Units sold', row => num(row.units)];
  const sales = ['Net sales', row => cash(row.revenue_cents)];
  let content;
  if (type === 'summary') {
    content = `<div class="rpt-body">
      ${reportStats([['Net sales', cash(data.total_cents)], ['Sales recorded',num(data.sales_count)], ['Units sold',num(data.units_sold)], ['Gross profit',reportProfit(data.gross_profit_cents)]], 'rpt-lead-stats')}
      ${section('Sales breakdown', reportStats([['Sales before discounts',cash(data.sales_before_discount_cents)], ['Discounts',cash(data.discount_cents)], ['Average sale',data.sales_count ? cash(data.average_cents) : '—'], ['Cost of items sold',cash(data.total_cost_cents)]]))}
      ${section('Current stock', reportStats([['Units in stock',num(data.inventory_units)], ['Value at selling prices',cash(data.inventory_cents)], ['Products low on stock',num(data.low_stock.length)]]))}
      ${reportNotes(data, Boolean(data.sales_count))}
    </div>`;
  } else if (type === 'products') {
    const rows = [...data.product_summary].sort((a,b) => b.units - a.units);
    const columns = [products, units, sales, ['Discounts',r => cash(r.discount_cents)], ['Cost of items sold',r => cash(r.cost_total_cents)], ['Gross profit',r => reportProfit(r.gross_profit_cents)]];
    const totals = ['Total',num(data.units_sold),cash(data.total_cents),cash(data.discount_cents),cash(data.total_cost_cents),reportProfit(data.gross_profit_cents)];
    content = `<div class="rpt-body">${section('Products ranked by units sold',reportTable('Sales by product',rows,columns,{wide:true,totals}))}${reportNotes(data, rows.length > 0)}</div>`;
  } else if (type === 'top-sellers') {
    const ranked = ['Product', (row, i) => `<span class="rpt-rank">${i + 1}.</span> ${reportProduct(row)}`];
    content = !data.top_units.length && !data.top_revenue.length ? '<div class="rpt-body"><p class="rpt-empty">No sales in this period.</p></div>' : `<div class="rpt-body rpt-top-grid">${section('Top 5 by units sold', reportTable('Top sellers by units sold',data.top_units,[ranked,units,sales]))}${section('Top 5 by net sales', reportTable('Top sellers by net sales',data.top_revenue,[ranked,sales,units]))}</div>`;
  } else {
    const columns = [products,['In stock', r => num(r.quantity)],['Low-stock level', r => num(r.reorder_level)]];
    content = `<div class="rpt-body">${section(`${num(data.low_stock.length)} ${data.low_stock.length === 1 ? 'product' : 'products'} low on stock`, reportTable('Products low on stock',data.low_stock,columns,{empty:'No active products are at or below their low-stock level.'}))}</div>`;
  }
  $('#report-output').innerHTML = `<article class="report-document" aria-label="${reportTypes[type]}">${rptHeader(data,type)}${content}
    <footer class="rpt-footer">${type === 'low-stock' ? 'Active products only.' : 'Confirmed changes only. Sync all devices before sharing.'}</footer></article>`;
}
function validReportData(data, period) {
  if (data?.kind === 'expenses') return data.period === period && typeof data.company_name === 'string' && typeof data.timezone === 'string' && Number.isFinite(Date.parse(data.generated_at)) && Number.isFinite(Date.parse(data.start)) && Number.isFinite(Date.parse(data.end)) && Array.isArray(data.items) && Array.isArray(data.by_category);
  if (!data || data.period !== period || typeof data.company_name !== 'string' || typeof data.timezone !== 'string' || !Number.isFinite(Date.parse(data.generated_at)) || !Array.isArray(data.low_stock)) return false;
  return period === 'stock' || (Number.isFinite(Date.parse(data.start)) && Number.isFinite(Date.parse(data.end)) &&
    ['product_summary','top_units','top_revenue'].every(key => Array.isArray(data[key])));
}
$('#report-type').addEventListener('change', clearReport);
$('#report-period').addEventListener('change', clearReport);
$('#report-form').addEventListener('submit', async event => {
  event.preventDefault();
  if (!device.online || !canReport() || state.view !== 'reports' || reportBusy || device.syncing) {
    if (device.syncing && canReport()) reportError('Wait for syncing to finish, then try again.');
    return;
  }
  const type = selectedReport(), period = selectedReportPeriod();
  if (!Object.hasOwn(reportTypes,type) || !(period === 'stock' || Object.hasOwn(reportPeriods,period))) return;
  clearReport();
  const generation = reportGeneration, ctx = context();
  reportBusy = 'create'; renderReportControls();
  $('#report-output').innerHTML = '<div class="rpt-placeholder"><strong>Creating report…</strong></div>';
  $('#report-status').textContent = 'Creating report';
  const valid = () => generation === reportGeneration && current(ctx) && state.view === 'reports' && location.hash === '#reports' && device.online && canReport() && selectedReport() === type && selectedReportPeriod() === period;
  try {
    const before = await verified(ctx);
    if (!valid()) return;
    const response = await request(`${type === 'expenses' ? '/api/expenses' : '/api/reports'}?period=${encodeURIComponent(period)}`,{headers:syncHeaders(before.user)});
    const data = await responseData(response);
    if (!valid()) return;
    if (response.status === 401) { await lockWorkspace(ctx, 'Your session ended. Sign in online to continue.'); return; }
    if (!response.ok) throw httpError(response,data);
    if (!validReportData(data, period)) throw new Error('The report did not load correctly. Try again.');
    const after = await verified(ctx);
    if (!valid() || before.csrf_token !== after.csrf_token || before.user.role !== after.user.role) return;
    displayReport(data,type); reportData = data;
    $('#report-status').textContent = `${reportTypes[type]} is ready.`;
  } catch (error) {
    if (valid()) {
      if (error.transport) connectionError(error);
      $('#report-output').innerHTML = reportPlaceholder;
      $('#report-status').textContent = '';
      reportError(error.message);
    }
  } finally { if (generation === reportGeneration) { reportBusy = ''; renderReportControls(); } }
});
$('#print-report').addEventListener('click', async () => {
  if (!device.online || !canReport() || !reportData || state.view !== 'reports' || reportBusy) return;
  const generation = reportGeneration, ctx = context(), token = state.session.csrf_token;
  reportError(); reportBusy = 'print'; renderReportControls();
  try {
    const session = await verified(ctx);
    if (generation === reportGeneration && current(ctx) && device.online && canReport() && state.view === 'reports' && location.hash === '#reports' && reportData && token === session.csrf_token) window.print();
  } catch (error) {
    if (generation === reportGeneration && current(ctx)) {
      if (error.transport) connectionError(error);
      reportError(error.message);
    }
  } finally { if (generation === reportGeneration) { reportBusy = ''; renderReportControls(); } }
});
function reportCsvRows(data, type) {
  if (type === 'expenses') return {headers:['date','category','note','amount_cents','added_by'], rows:data.items.map(row=>[row.spent_on,row.category,row.note,row.amount_cents,row.added_by||''])};
  if (type === 'products') return {headers:['product','sku','units_sold','revenue_cents','discount_cents','cost_total_cents','gross_profit_cents','unknown_cost_units'], rows:data.product_summary.map(row=>[row.name,row.sku,row.units,row.revenue_cents,row.discount_cents,row.cost_total_cents,row.gross_profit_cents,row.unknown_cost_units])};
  if (type === 'top-sellers') return {headers:['ranking','rank','product','sku','units_sold','revenue_cents'], rows:[...data.top_units.map((row,i)=>['units',i+1,row.name,row.sku,row.units,row.revenue_cents]),...data.top_revenue.map((row,i)=>['revenue',i+1,row.name,row.sku,row.units,row.revenue_cents])]};
  if (type === 'low-stock') return {headers:['product','sku','quantity','reorder_level'], rows:data.low_stock.map(row=>[row.name,row.sku,row.quantity,row.reorder_level])};
  const fields=['company_name','period','label','start','end','timezone','generated_at','sales_count','total_cents','sales_before_discount_cents','units_sold','average_cents','discount_cents','total_cost_cents','gross_profit_cents','inventory_units','inventory_cents','low_stock_count','unknown_cost_units'];
  return {headers:fields, rows:[fields.map(field=>field==='low_stock_count'?data.low_stock.length:(data[field]??''))]};
}
$('#export-report').addEventListener('click', () => {
  if (!canReport() || !reportData || reportBusy) return;
  const type=selectedReport(), {headers,rows}=reportCsvRows(reportData,type);
  const cell=value=>{let text=String(value??'');if(typeof value==='string'&&/^[\s]*[=+@-]/.test(text))text="'"+text;return `"${text.replaceAll('"','""')}"`;};
  const content='\uFEFF'+[headers,...rows].map(row=>row.map(cell).join(',')).join('\r\n');
  const url=URL.createObjectURL(new Blob([content],{type:'text/csv;charset=utf-8'}));
  const link=document.createElement('a');link.href=url;link.download=`stocbay-${type}-${selectedReportPeriod()}.csv`;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
});
if ('serviceWorker' in navigator) {
  navigator.serviceWorker.addEventListener('controllerchange', () => { device.shell = Boolean(navigator.serviceWorker.controller); renderSync(); });
  device.shell = Boolean(navigator.serviceWorker.controller);
  navigator.serviceWorker.register('/sw.js',{updateViaCache:'none'}).catch(() => { if (!device.shell && state.session) {device.detail = 'The offline page could not be installed; transactions can still be queued on this page.'; renderSync();} });
}
void init();
