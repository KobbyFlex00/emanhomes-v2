# Eman Homes repository guidance

## Project

This is the production Django application for Eman Homes Limited GH. It is hosted on Vercel (project `emanhomes`) with a Neon PostgreSQL database; Vercel deploys `main` to production. Hosting details and the go-live checklist are in `docs/vercel-neon-migration.md`.

## Branches

- `main`: production. Vercel deploys every push to emanhomes.com.
- Work happens on `feature/*` or `hotfix/*` branches. Every pushed branch gets a Vercel preview deployment (Vercel login required, noindex) that uses its own database (the Neon `staging` branch, never production). There is no separate staging site: check the preview, then merge to `main`.

The Phase 0 audit and open risks are tracked in `docs/architecture-audit.md`.

## Safety

- Preserve the existing `core` models, migrations, admin workflows, and templates unless a migration plan is reviewed.
- Never reset, drop, or replace the production database.
- Previews and tests must never use the production database: previews use the Neon `staging` branch (the preview database), production uses the Neon `main` branch.
- Keep secrets in Vercel environment variables; never commit `.env` files, SMTP credentials, database URLs, or Cloudinary secrets.
- Do not invent property records, prices, addresses, testimonials, legal claims, or contact details.

## Validation

Before proposing a merge:

```powershell
$env:SECRET_KEY = "local-test-secret"
$env:DEBUG = "true"
$env:ALLOWED_HOSTS = "localhost,127.0.0.1"
python manage.py check
python manage.py test
```

Review migrations and run `git diff --check`. Production deployment requires a signed-off preview, a restore point for the production database (Neon branch or snapshot) when migrations change data, and an explicit promotion decision.
