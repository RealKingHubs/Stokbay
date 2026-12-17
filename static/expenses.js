'use strict';
// Expense tracking: a per-business switch, the Expenses screen, and the printable expense report.
// It relies on helpers from app.js (api, notify, money, parsePrice, reportTable, rptHeader, reportStats).
(() => {
  const view = document.getElementById('view-expenses');
  if (!view) return;
  const form = document.getElementById('expense-form');
  const output = document.getElementById('expense-output');
  const periodSelect = document.getElementById('expense-period');
  const deletePeriodSelect = document.getElementById('expense-delete-period');
  const deleteRangeButton = document.getElementById('delete-expenses-range');
  const printButton = document.getElementById('print-expenses');
  const exportButton = document.getElementById('expense-export');
  const importButton = document.getElementById('expense-import');
  const offlineNote = document.getElementById('expense-offline');
  const errorBox = document.getElementById('expense-error');
  const toggle = document.getElementById('expenses-toggle');
  let data = null;
  let loadId = 0;

  const day = (iso) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(iso + 'T00:00:00Z'));
  const showError = (message = '') => { errorBox.textContent = message; errorBox.hidden = !message; };

  const itemsTable = (rows, manage) => {
    if (!rows.length) return '<p class="rpt-empty">No expenses in this period.</p>';
    const body = rows.map((row) => `<tr>
      <td class="rpt-product"><strong>${esc(day(row.spent_on))}</strong>${row.added_by ? `<small>Added by ${esc(row.added_by)}</small>` : ''}</td>
      <td>${esc(row.category)}</td>
      <td>${row.note ? esc(row.note) : '<span class="muted">No note</span>'}</td>
      <td class="numeric">${money(row.amount_cents)}</td>
      ${manage ? `<td class="numeric no-print"><button type="button" class="text-button danger-link" data-expense-delete="${row.id}" aria-label="Delete expense: ${esc(row.category)}, ${money(row.amount_cents)}">Delete</button></td>` : ''}</tr>`).join('');
    return `<div class="rpt-table-box"><table class="rpt-table rpt-table-wide expense-table" aria-label="Expenses"><thead><tr>
      <th scope="col">Date</th><th scope="col">Category</th><th scope="col">Note</th><th scope="col" class="numeric">Amount</th>${manage ? '<th scope="col" class="numeric no-print"><span class="sr-only">Actions</span></th>' : ''}</tr></thead><tbody>${body}</tbody></table></div>`;
  };

  // The same document is used on the Expenses screen and in Reports, so both print identically.
  const documentHtml = (d, manage = false) => {
    const categories = reportTable('Expenses by category', d.by_category, [
      ['Category', (row) => `<strong>${esc(row.category)}</strong>`],
      ['Entries', (row) => number(row.count)],
      ['Amount', (row) => money(row.total_cents)],
    ], { empty: 'No expenses in this period.', totals: ['Total', number(d.count), money(d.total_cents)] });
    return `<article class="report-document" aria-label="Expenses">${rptHeader(d, 'expenses')}
      <div class="rpt-body">
        ${reportStats([['Total spent', money(d.total_cents)], ['Entries', number(d.count)], ['Average entry', money(d.average_cents)], ['Top category', esc(d.by_category[0]?.category || 'None')]])}
        <section class="rpt-section"><h3>By category</h3>${categories}</section>
        <section class="rpt-section"><h3>All expenses${d.truncated ? ' (latest 500)' : ''}</h3>${itemsTable(d.items, manage)}</section>
      </div>
      <footer class="rpt-footer">Recorded expenses only. Sales and profit reports are separate.</footer></article>`;
  };

  const renderControls = () => {
    const online = device.online;
    offlineNote.hidden = online;
    printButton.disabled = !online || !data;
    exportButton.disabled = !online || !data;
    importButton.disabled = !online || !['owner','manager'].includes(state.session?.user.role) || !expensesOn();
    deleteRangeButton.disabled = !online || !['owner','manager'].includes(state.session?.user.role) || !expensesOn();
    form.querySelectorAll('input,button').forEach((el) => { el.disabled = !online; });
  };

  async function load() {
    renderControls();
    if (!device.online) { output.innerHTML = ''; return; }
    const mine = ++loadId;
    output.innerHTML = '<div class="rpt-placeholder"><strong>Loading expenses…</strong></div>';
    try {
      const result = await api('/api/expenses?period=' + encodeURIComponent(periodSelect.value));
      if (mine !== loadId) return;
      data = result;
      output.innerHTML = documentHtml(result, true);
    } catch (error) {
      if (mine !== loadId) return;
      data = null;
      output.innerHTML = `<div class="empty"><strong>Couldn’t load expenses.</strong>${esc(error.message)}<br><button type="button" class="text-button" id="expense-retry">Try again ↻</button></div>`;
    }
    renderControls();
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    showError();
    const amount = parsePrice(form.elements.amount.value.trim().replace(/,/g, ''));
    const category = form.elements.category.value.trim();
    if (!category || !Number.isSafeInteger(amount) || amount < 1) { showError('Enter a category and an amount above zero, like 2500 or 2500.50.'); return; }
    const submit = form.querySelector('[type="submit"]');
    submit.disabled = true;
    try {
      await api('/api/expenses', { method: 'POST', body: { spent_on: form.elements.spent_on.value, category, note: form.elements.note.value.trim(), amount_cents: amount } });
      form.elements.amount.value = '';
      form.elements.note.value = '';
      notify('Expense added.');
      await load();
      form.elements.amount.focus();
    } catch (error) { showError(error.message); }
    finally { submit.disabled = !device.online; }
  });

  output.addEventListener('click', async (event) => {
    if (event.target.closest('#expense-retry')) { void load(); return; }
    const button = event.target.closest('[data-expense-delete]');
    if (!button) return;
    const row = data?.items.find((item) => String(item.id) === button.dataset.expenseDelete);
    if (!row) return;
    const confirmed = await StocbayUI.confirm({ title: 'Delete this expense?', message: `${row.category}, ${money(row.amount_cents)} on ${day(row.spent_on)}. This cannot be undone.`, confirmLabel: 'Delete', tone: 'danger' });
    if (!confirmed) return;
    try {
      await api('/api/expenses/' + encodeURIComponent(row.id), { method: 'DELETE' });
      notify('Expense deleted.');
      await load();
    } catch (error) { notify(error.message); }
  });

  periodSelect.addEventListener('change', () => void load());
  deleteRangeButton.addEventListener('click', async () => {
    if (!device.online || !['owner','manager'].includes(state.session?.user.role)) return;
    deleteRangeButton.disabled = true;
    try {
      const period = deletePeriodSelect.value;
      const preview = await api('/api/expenses/delete-preview?period=' + encodeURIComponent(period));
      if (!preview.count) {
        notify(`No expenses found in ${preview.label}.`);
        return;
      }
      const confirmed = await StocbayUI.confirm({
        title: 'Delete these expenses?',
        message: `This will permanently delete ${number(preview.count)} expenses totaling ${money(preview.total_cents)} from ${day(preview.start)} to ${day(preview.end)} (${preview.label}). This cannot be undone.`,
        confirmLabel: `Delete ${number(preview.count)} expenses`, tone: 'danger',
      });
      if (!confirmed) return;
      const result = await api('/api/expenses/bulk?period=' + encodeURIComponent(period), {
        method: 'DELETE', body: { expected_count: preview.count },
      });
      notify(`${number(result.deleted)} expenses deleted.`);
      await load();
    } catch (error) { notify(error.message); }
    finally { deleteRangeButton.disabled = !device.online || !['owner','manager'].includes(state.session?.user.role) || !expensesOn(); }
  });
  printButton.addEventListener('click', () => { if (device.online && data) window.print(); });
  exportButton.addEventListener('click', () => {
    if (!device.online || !data) return;
    const link = document.createElement('a');
    link.href = '/api/expenses/export.csv?period=' + encodeURIComponent(periodSelect.value);
    link.download = `stocbay-expenses-${periodSelect.value}.csv`;
    link.click();
  });

  const sync = () => {
    const on = expensesOn();
    toggle.setAttribute('aria-checked', String(on));
    document.getElementById('expenses-toggle-state').textContent = on ? 'On' : 'Off';
    toggle.disabled = !device.online || state.session?.user.role !== 'owner';
    toggle.title = device.online ? '' : 'Reconnect to change this setting.';
  };
  toggle.addEventListener('click', async () => {
    const next = !expensesOn();
    toggle.disabled = true;
    try {
      await api('/api/settings/expenses', { method: 'PUT', body: { enabled: next } });
      state.session.user.expenses_enabled = next;
      updateWorkspace();
      if (!next && state.view === 'expenses') navigate('businesses');
      notify(next ? 'Expense tracking is on. Find Expenses in the menu.' : 'Expense tracking is off. Your saved expenses are kept.');
    } catch (error) { notify(error.message); }
    finally { sync(); }
  });

  window.StocbayExpenses = Object.freeze({
    sync,
    documentHtml,
    reload: load,
    onView(name) {
      if (name === 'businesses') sync();
      if (name !== 'expenses') return;
      if (!form.elements.spent_on.value) form.elements.spent_on.value = new Date().toLocaleDateString('en-CA');
      void load();
    },
  });
})();
