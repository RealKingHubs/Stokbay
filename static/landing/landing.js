'use strict';
// Renders the landing page from StocbayLanding data and adds small behaviours.
(() => {
  const data = window.StocbayLanding;
  const root = document.getElementById('landing');
  if (!data || !root) return;
  const year = document.getElementById('footer-year');
  if (year) year.textContent = String(new Date().getFullYear());

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const mount = (id, items, build) => {
    const host = document.getElementById(id);
    if (host) host.replaceChildren(...items.map(build));
  };

  const step = (item, index) => {
    const card = el('li', 'sb-step');
    card.append(el('span', 'sb-step-num', String(index + 1)), el('h3', '', item.title), el('p', '', item.text));
    return card;
  };
  const feature = (item) => {
    const card = el('article', 'sb-feature');
    card.append(el('h3', '', item.title), el('p', '', item.text));
    return card;
  };
  const plan = (item) => {
    const card = el('article', item.featured ? 'sb-plan sb-plan-featured' : 'sb-plan');
    const price = el('p', 'sb-price');
    const amount = el('strong', '', '...');
    amount.dataset.publicPrice = item.id;
    const unit = el('span', '', '/ month');
    unit.dataset.publicUnit = '';
    unit.hidden = true;
    price.append(amount, unit);
    const perks = el('ul', 'sb-perks');
    perks.append(...item.perks.map((perk) => el('li', '', perk)));
    const button = el('button', 'sb-btn ' + (item.featured ? 'sb-btn-primary' : 'sb-btn-ghost'), item.cta);
    button.type = 'button';
    button.dataset.entryAuth = 'register';
    card.append(el('p', 'sb-tier', item.featured ? item.tier + ', 3 month trial' : item.tier), el('h3', '', item.name), el('p', 'sb-muted', item.text), price, perks, button);
    if (item.note) card.append(el('p', 'sb-note', item.note));
    return card;
  };
  const faq = (item) => {
    const box = el('details', 'sb-faq');
    box.append(el('summary', '', item.q), el('p', '', item.a));
    return box;
  };

  mount('sb-steps', data.steps, step);
  mount('sb-features', data.features, feature);
  mount('sb-plans', data.plans, plan);
  mount('sb-faqs', data.faqs, faq);

  // Theme toggle shares the app's saved setting: system, light or dark.
  const themeButton = document.getElementById('sb-theme');
  const modes = ['system', 'light', 'dark'];
  const labels = { system: 'System', light: 'Light', dark: 'Dark' };
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  const applyMode = (mode, save) => {
    const dark = mode === 'dark' || (mode === 'system' && media.matches);
    document.documentElement.dataset.themeMode = mode;
    document.documentElement.dataset.effectiveTheme = dark ? 'dark' : 'light';
    if (themeButton) themeButton.textContent = labels[mode];
    if (!save) return;
    try { localStorage.setItem('stockroom-theme-mode', mode); } catch { /* Setting still applies for this visit. */ }
  };
  if (themeButton) {
    applyMode(document.documentElement.dataset.themeMode || 'system', false);
    themeButton.addEventListener('click', () => {
      const current = modes.indexOf(document.documentElement.dataset.themeMode);
      applyMode(modes[(current + 1) % modes.length], true);
    });
  }

  const nav = document.getElementById('sb-nav');
  const toggle = document.getElementById('sb-menu-toggle');
  if (nav) {
    window.addEventListener('scroll', () => nav.classList.toggle('is-stuck', window.scrollY > 12), { passive: true });
  }
  if (nav && toggle) {
    toggle.addEventListener('click', () => {
      const open = nav.classList.toggle('is-open');
      toggle.setAttribute('aria-expanded', String(open));
    });
    nav.addEventListener('click', (event) => {
      if (event.target.closest('a')) nav.classList.remove('is-open');
    });
  }

  const targets = root.querySelectorAll('[data-reveal]');
  if (!('IntersectionObserver' in window)) return;
  root.classList.add('sb-js');
  const observer = new IntersectionObserver((entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      entry.target.classList.add('is-visible');
      observer.unobserve(entry.target);
    });
  }, { threshold: 0.12 });
  targets.forEach((node) => observer.observe(node));
})();
