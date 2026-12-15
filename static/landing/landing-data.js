'use strict';
// Landing page content lives here so copy changes never touch markup or logic.
window.StocbayLanding = Object.freeze({
  steps: [
    { title: 'Add your products', text: 'Type them in or import a spreadsheet. Set prices, categories and the stock you have today.' },
    { title: 'Record each sale', text: 'Enter what sold and what the customer paid. Stock goes down on its own.' },
    { title: 'See where you stand', text: 'Check what is low, what sells fast and what you made this week.' },
  ],
  features: [
    { title: 'Works without data', text: 'Network down? Keep selling. Sales are saved on your phone and sync when you are back online.' },
    { title: 'Your team, your rules', text: 'Owners see profit. Staff record sales. Viewers only look. Everyone gets the right access.' },
    { title: 'More than one shop', text: 'Run several businesses from one login and switch between them in a tap.' },
    { title: 'Honest reports', text: 'Printable summaries with real cost and profit, and optional weekly emails.' },
  ],
  plans: [
    { id: 'basic', tier: 'Basic', name: 'One business', text: 'A single workspace for products, sales and reports.', perks: ['Products and stock tracking', 'Sales and reports', 'Team access'], cta: 'Create a workspace' },
    { id: 'standard', tier: 'Standard', name: 'Growing business', text: 'Up to five workspaces under one account.', perks: ['Five business workspaces', 'Switch between shops instantly', 'Separate teams and reports'], cta: 'Start free trial', featured: true, note: 'No card needed to start.' },
    { id: 'premium', tier: 'Premium', name: 'Many businesses', text: 'Unlimited workspaces for larger portfolios.', perks: ['Unlimited workspaces', 'Switch between shops instantly', 'Separate teams and reports'], cta: 'Create a workspace' },
  ],
  faqs: [
    { q: 'Do I need a card to try it?', a: 'No. Every new account gets three months of Standard free, with no card.' },
    { q: 'What happens if my internet goes off?', a: 'Keep recording sales and restocks. They wait safely on your device and sync in order when you reconnect.' },
    { q: 'Can my staff see my profit?', a: 'No. Cost and profit are only shown to owners and managers. Staff and viewers never receive those figures.' },
    { q: 'Can I bring my existing list?', a: 'Yes. Import products and past sales from a CSV or Excel file.' },
  ],
});
