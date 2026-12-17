'use strict';

(() => {
  const buttons = [...document.querySelectorAll('[data-pwa-install]')];
  const dialog = document.getElementById('pwa-install-dialog');
  const message = document.getElementById('pwa-install-message');
  const steps = document.getElementById('pwa-install-steps');
  let installPrompt = null;

  if (!buttons.length || !dialog || !message || !steps) return;

  const ios = /iPhone|iPad|iPod/i.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const installed = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const refresh = () => buttons.forEach(button => { button.hidden = installed(); });

  function showInstructions() {
    steps.replaceChildren();
    let instructions;
    if (ios) {
      message.textContent = 'Install Stocbay from Safari to keep it one tap away. Your business data stays with your account and syncs across devices.';
      instructions = ['Open this page in Safari.', 'Tap the Share button.', 'Choose “Add to Home Screen”, then tap “Add”.'];
    } else if (installPrompt) {
      message.textContent = 'Add Stocbay to this device for quicker access. Your business data stays with your account and syncs across devices.';
      instructions = [];
    } else {
      message.textContent = 'Use your browser menu to install Stocbay or add it to your home screen. Your business data stays with your account and syncs across devices.';
      instructions = ['Open this page in your browser menu (usually ⋮ or Share).', 'Choose “Install app” or “Add to Home screen”.'];
    }
    for (const text of instructions) {
      const item = document.createElement('li');
      item.textContent = text;
      steps.append(item);
    }
    if (!dialog.open) dialog.showModal();
  }

  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installPrompt = event;
  });

  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    refresh();
  });

  buttons.forEach(button => button.addEventListener('click', async () => {
    if (installed()) return refresh();
    if (!installPrompt) return showInstructions();
    const prompt = installPrompt;
    installPrompt = null;
    await prompt.prompt();
    const choice = await prompt.userChoice;
    if (choice?.outcome === 'accepted') buttons.forEach(item => { item.hidden = true; });
    else showInstructions();
  }));

  document.getElementById('pwa-install-close')?.addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  refresh();
})();
