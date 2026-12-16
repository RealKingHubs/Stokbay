'use strict';
// Navigation layer: SVG icons for the sidebar, plus a bottom tab bar and "More" sheet on phones.
// It mirrors the sidebar links, so roles and routing stay owned by app.js.
(() => {
  const workspace = document.getElementById('workspace');
  const source = workspace && workspace.querySelector('.navigation');
  if (!source) return;

  const NS = 'http://www.w3.org/2000/svg';
  const PATHS = {
    overview: 'M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-3H4zM14 7h6V4h-6z',
    products: 'M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9',
    sales: 'M4 17l5-5 4 4 7-8M15 8h5v5',
    reports: 'M5 20V11M12 20V4M19 20v-6',
    expenses: 'M4 7h14a2 2 0 012 2v9a2 2 0 01-2 2H4zM4 7l11-3v3M16 14h4',
    team: 'M9 11a3 3 0 100-6 3 3 0 000 6zM3 20c0-3 2.7-5 6-5s6 2 6 5M17 11a2.5 2.5 0 100-5M18 15c2 .4 3 2 3 5',
    businesses: 'M4 20V8l8-4 8 4v12M9 20v-6h6v6',
    billing: 'M3 7h18v10H3zM3 11h18M7 15h3',
    more: 'M5 12h.01M12 12h.01M19 12h.01',
  };
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = (name) => {
    const svg = document.createElementNS(NS, 'svg');
    const path = document.createElementNS(NS, 'path');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('d', PATHS[name] || PATHS.more);
    svg.append(path);
    const wrap = el('span', 'nav-icon');
    wrap.append(svg);
    return wrap;
  };
  const links = () => [...source.querySelectorAll('a[data-view]')];
  const isCurrent = (link) => link.getAttribute('aria-current') === 'page' || link.classList.contains('active');

  links().forEach((link) => {
    const fresh = icon(link.dataset.view);
    const old = link.querySelector('.nav-icon');
    if (old) old.replaceWith(fresh);
    else link.prepend(fresh);
  });

  const bar = el('nav', 'tabbar');
  bar.setAttribute('aria-label', 'Quick navigation');
  const backdrop = el('div', 'sheet-backdrop');
  const sheet = el('div', 'sheet');
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-modal', 'true');
  sheet.setAttribute('aria-label', 'More');
  sheet.tabIndex = -1;
  workspace.append(bar, backdrop, sheet);

  let lastFocus = null;
  const closeSheet = () => {
    backdrop.classList.remove('open');
    sheet.classList.remove('open');
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  };
  const openSheet = (from) => {
    lastFocus = from;
    backdrop.classList.add('open');
    sheet.classList.add('open');
    sheet.focus();
  };

  const setTheme = (mode) => {
    const select = document.getElementById('theme-mode');
    if (!select) return;
    select.value = mode;
    select.dispatchEvent(new Event('change', { bubbles: true }));
    sheet.querySelectorAll('.seg button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.mode === mode)));
  };
  const themeControl = () => {
    const box = el('div', 'seg');
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', 'Colour theme');
    const current = document.documentElement.dataset.themeMode || 'system';
    ['system', 'light', 'dark'].forEach((mode) => {
      const button = el('button', '', mode[0].toUpperCase() + mode.slice(1));
      button.type = 'button';
      button.dataset.mode = mode;
      button.setAttribute('aria-pressed', String(mode === current));
      button.addEventListener('click', () => setTheme(mode));
      box.append(button);
    });
    return box;
  };
  const clone = (link, className) => {
    const a = el('a', className);
    a.href = link.getAttribute('href');
    a.append(icon(link.dataset.view), el('span', '', link.textContent.trim()));
    if (isCurrent(link)) a.setAttribute('aria-current', 'page');
    return a;
  };

  const render = () => {
    const list = links().filter((link) => !link.hidden);
    const main = list.slice(0, 4);
    const rest = list.slice(4);
    const more = el('button', 'tab');
    more.type = 'button';
    more.setAttribute('aria-haspopup', 'dialog');
    more.append(icon('more'), el('span', '', 'More'));
    more.addEventListener('click', () => openSheet(more));
    if (rest.some(isCurrent)) more.setAttribute('aria-current', 'page');
    bar.replaceChildren(...main.map((link) => clone(link, 'tab')), more);
    sheet.replaceChildren(el('div', 'sheet-grip'), ...rest.map((link) => clone(link, 'sheet-link')), el('p', 'sheet-label', 'Appearance'), themeControl());
  };

  backdrop.addEventListener('click', closeSheet);
  sheet.addEventListener('click', (event) => { if (event.target.closest('a')) closeSheet(); });
  document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && sheet.classList.contains('open')) closeSheet(); });
  window.addEventListener('hashchange', render);
  new MutationObserver(render).observe(source, { subtree: true, attributes: true, attributeFilter: ['hidden', 'aria-current', 'class'] });
  render();
})();
