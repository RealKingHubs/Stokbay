'use strict';
// Shared UI helpers: toasts and confirmations that replace the browser's plain alert boxes.
window.StocbayUI = (() => {
  const NS = 'http://www.w3.org/2000/svg';
  const PATHS = {
    success: 'M5 12.5l4.5 4.5L19 7.5',
    error: 'M12 7v6M12 17h.01',
    warning: 'M12 7v6M12 17h.01',
    info: 'M12 11v5M12 8h.01',
  };
  const ERROR_WORDS = /could ?n.t|can.t|cannot|fail|error|invalid|unable|denied|blocked|expired|not allowed|not found/i;

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = (kind) => {
    const wrap = el('span', 'sb-ic');
    const svg = document.createElementNS(NS, 'svg');
    const path = document.createElementNS(NS, 'path');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    path.setAttribute('d', PATHS[kind] || PATHS.info);
    svg.append(path);
    wrap.append(svg);
    return wrap;
  };

  const stack = el('div', 'sb-toasts');
  stack.setAttribute('role', 'status');
  stack.setAttribute('aria-live', 'polite');
  document.body.append(stack);

  const toast = (message, type) => {
    if (!message) return;
    const kind = type || (ERROR_WORDS.test(message) ? 'error' : 'success');
    const node = el('div', 'sb-toast sb-toast-' + kind);
    const close = el('button', 'sb-toast-close', '\u00d7');
    close.type = 'button';
    close.setAttribute('aria-label', 'Dismiss message');
    node.append(icon(kind), el('p', '', message), close);
    stack.append(node);
    while (stack.children.length > 3) stack.firstElementChild.remove();

    let timer = 0;
    const dismiss = () => {
      clearTimeout(timer);
      node.classList.add('is-leaving');
      setTimeout(() => node.remove(), 200);
    };
    const arm = () => { timer = setTimeout(dismiss, kind === 'error' ? 8000 : 4500); };
    node.addEventListener('mouseenter', () => clearTimeout(timer));
    node.addEventListener('mouseleave', arm);
    close.addEventListener('click', dismiss);
    arm();
  };

  // Resolves true when the person confirms, false for cancel, Escape or a click outside.
  const confirm = ({ title, message, points = [], confirmLabel = 'Continue', cancelLabel = 'Cancel', tone = 'info' }) => new Promise((resolve) => {
    const dialog = el('dialog', 'sb-confirm sb-confirm-' + tone);
    dialog.setAttribute('aria-label', title);
    const list = el('ul', 'sb-points');
    list.append(...points.map((point) => el('li', '', point)));
    const cancel = el('button', 'button secondary', cancelLabel);
    const ok = el('button', 'button ' + (tone === 'danger' ? 'danger' : 'primary'), confirmLabel);
    cancel.type = 'button';
    ok.type = 'button';
    (tone === 'info' ? ok : cancel).autofocus = true;
    const actions = el('div', 'sb-confirm-actions');
    actions.append(cancel, ok);
    dialog.append(icon(tone === 'info' ? 'info' : 'warning'), el('h2', '', title), el('p', 'sb-confirm-message', message));
    if (points.length) dialog.append(list);
    dialog.append(actions);

    ok.addEventListener('click', () => dialog.close('ok'));
    cancel.addEventListener('click', () => dialog.close('cancel'));
    dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close('cancel'); });
    dialog.addEventListener('close', () => {
      const confirmed = dialog.returnValue === 'ok';
      dialog.remove();
      resolve(confirmed);
    });
    document.body.append(dialog);
    dialog.showModal();
  });

  return Object.freeze({ toast, confirm });
})();
