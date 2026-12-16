# Developer documentation

Use these guides to understand and change Stocbay. For application setup, start with the root [README](../README.md). For Render production deployment, use [render.md](render.md). For deployment and data operations, use [RUNBOOK.md](../RUNBOOK.md). For daily product workflows, use [USER_GUIDE.md](../USER_GUIDE.md).

## Guides

- [Development setup and change guide](development/README.md): local workflow, module responsibilities, and safe change steps.
- [Architecture and code map](architecture/README.md): request flow, data ownership, authorization, and offline behavior.
- [Testing guide](testing/README.md): local test and syntax-check commands, CI coverage, and safe test data.
- [Render production deployment guide](render.md): step-by-step setup for Render, Supabase PostgreSQL, domains, billing, and scheduled reports.

The app's runtime paths (`app.py`, `templates/`, `static/`, and `supabase/`) are intentionally kept at their established locations because launch commands, imports, deployment, and browser asset URLs depend on them.
