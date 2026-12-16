# Moving hosting from Render to Vercel + Neon

Status: **going live on Vercel + Neon with a fresh database (2026-12-16).** The Render
services and database were deleted earlier, so there is no Render data to copy and no Render
staging service. Vercel previews on the Neon `staging` branch are the staging environment.

## Current setup

- **Neon** project `emanhomes` (`cold-dust-31214851`), AWS London `aws-eu-west-2`, Postgres 17,
  Free plan. Branches: `main` (production) and `staging` (used by every preview).
  Database `emanhomes`, role `emanhomes_owner`.
- **Vercel** project `emanhomes` (team "kobbyflex00's projects"), linked to
  `kobbyflex00/emanhomes-v2`, framework Django, functions in `lhr1`. Previews have Vercel
  Authentication on.
- **Domains:** `emanhomes.com` (production) and `www.emanhomes.com` (308 redirect to the bare
  domain) are added to the Vercel project. DNS is managed outside Vercel, on the
  `managedns.org` nameservers.
- **Staging (previews):** migrated, admin account created, smoke-tested.

## Going live checklist

1. In Vercel, give Production its own values: `DATABASE_URL` = Neon `main` **pooled** URL,
   `DATABASE_URL_UNPOOLED` = Neon `main` **direct** URL, and a new `SECRET_KEY`. Keep the
   Neon `staging` URLs for Preview only.
2. Remove the project's Ignored Build Step (it switched production builds off), then deploy
   `main` to production. The build migrates the Neon `main` branch, creates the cache table
   and the admin account from the `DJANGO_SUPERUSER_*` variables.
3. Test the production `*.vercel.app` URL: `/healthz/`, home, listings, admin login, a photo
   upload to Cloudinary, and an enquiry with its notification email.
4. At the DNS provider, replace the `emanhomes.com` A record `216.24.57.1` (old Render) with the
   values Vercel shows for the domain, and point `www` at the CNAME Vercel shows. Do not touch
   the MX/TXT records used for email.
5. After DNS updates: check https://emanhomes.com, re-verify Google Search Console and
   UptimeRobot (`/healthz/`), and delete the `DJANGO_SUPERUSER_*` variables.

Rollback: Vercel Instant Rollback for code; Neon point-in-time restore for data.

## What changed in the code

| Area | Change |
|---|---|
| Platform detection | Settings recognise both `RENDER` and `VERCEL`. DEBUG is refused and `CLOUDINARY_URL` is required on either. |
| Hostnames | Vercel's `VERCEL_URL`, `VERCEL_BRANCH_URL` and `VERCEL_PROJECT_PRODUCTION_URL` are added to `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS`. |
| Search engines | `*.vercel.app` hosts and every Vercel **preview** deployment are noindex, like `*.onrender.com`. |
| Database | `conn_health_checks` is on, `DATABASE_CONN_MAX_AGE` is configurable, and Neon's pooled (`-pooler`) endpoint disables server-side cursors (PgBouncer transaction mode). |
| Enquiry rate limit | Moved from per-process memory to a database cache table (`django_cache`), so it holds across all serverless instances and gunicorn workers. If the table is missing, enquiries are let through and the error is logged. |
| Visitor IP | On Vercel, the IP comes from `x-vercel-forwarded-for` / `x-real-ip`. `CF-Connecting-IP` is no longer trusted there, because Vercel does not strip it and a bot could spoof it. |
| Python | 3.11 → 3.12 (Vercel supports 3.12–3.14). CI and Render follow `.python-version`. |
| Build | `scripts/vercel_build.py` (run by Vercel via `[tool.vercel.scripts]` in `pyproject.toml`): collectstatic, then `migrate`, `createcachetable` and `ensure_superuser` over the **direct** Neon URL. Render's `build.sh` also runs `createcachetable`. |
| Region | `vercel.json` pins functions to `lhr1` (London). Create the Neon project in **AWS Europe (London), `aws-eu-west-2`** so the app and database sit together. |

### When migrations run on Vercel

- **Production** builds: yes, by default.
- **Preview** builds: no, unless `MIGRATE_ON_BUILD=true`. Only enable it for previews whose
  `DATABASE_URL` is their own Neon branch, never the production database.
- `MIGRATE_ON_BUILD=false` skips them everywhere.

## Environment variables (Vercel project → Settings → Environment Variables)

| Variable | Production | Preview | Notes |
|---|---|---|---|
| `DATABASE_URL` | Neon `main` **pooled** URL | Neon `staging` pooled URL | |
| `DATABASE_URL_UNPOOLED` | Neon `main` direct URL | Neon `staging` direct URL | Used for migrations |
| `SECRET_KEY` | new random value | different random value | `python -c "from secrets import token_urlsafe; print(token_urlsafe(64))"` |
| `CLOUDINARY_URL` | your Cloudinary account | same, or a separate staging account | Uploaded photos are stored in Cloudinary |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Gmail address and app password | same | |
| `LEAD_NOTIFICATION_EMAIL`, `ADMIN_EMAILS` | where enquiries and errors go | same | |
| `ANALYTICS_MEASUREMENT_ID` | Google Analytics ID | leave empty | |
| `EMAIL_SUBJECT_PREFIX` | — | `[EmanHomes staging] ` | |
| `DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_EMAIL`, `DJANGO_SUPERUSER_PASSWORD` | only for a fresh database | only for a fresh database | Sensitive. A migrating build creates this admin account if it does not exist and never changes an existing one. Delete the variables after the first login |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | leave unset (defaults cover emanhomes.com) | leave unset | Vercel hostnames are added automatically |

Do not set `DEBUG`. Keep every secret in Vercel only, never in the repository.

## Clean-up after go-live

- Update `README.md`, `docs/operations.md` and `docs/staging-deployment.md`:
  Vercel replaces Render, Neon branches replace the staging database, and rollback becomes
  "Instant Rollback" in Vercel plus Neon's point-in-time restore.
- Remove `render.staging.yaml`, `build.sh` and the Render-only settings branches.
- Neon's Free plan suspends idle compute (cold start of a few hundred ms on the first visit
  after idle). For production, consider the Launch plan, which can disable suspension and
  keeps a longer restore window.
