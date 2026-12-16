# Moving hosting from Render to Vercel + Neon

Status: **code prepared, not yet migrated.** Render and its PostgreSQL database stay live
until the cutover below is done and verified. Nothing here changes production until DNS
is switched.

## Current setup (2026-12-14)

- **Neon** project `emanhomes` (`cold-dust-31214851`), AWS London `aws-eu-west-2`, Postgres 17,
  Free plan. Branches: `main` (future production, empty) and `staging` (empty, for previews).
  Database `emanhomes`, role `emanhomes_owner`.
- **Vercel** project `emanhomes` (team "kobbyflex00's projects"), linked to
  `kobbyflex00/emanhomes-v2`, framework Django, functions in `lhr1`.
  - Production builds are **switched off** by the project's Ignored Build Step, so pushes to
    `main` do nothing on Vercel until the cutover. Remove that command at cutover.
  - Previews have Vercel Authentication on (only signed-in team members can open them).
  - Preview variables already set: `MIGRATE_ON_BUILD=true`, `SITE_NOINDEX=true`,
    `EMAIL_SUBJECT_PREFIX`.
  - **Still to add (Preview):** `DATABASE_URL` (Neon `staging` pooled URL),
    `DATABASE_URL_UNPOOLED` (Neon `staging` direct URL), `SECRET_KEY`, `CLOUDINARY_URL`, and
    optionally `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `LEAD_NOTIFICATION_EMAIL`.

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
| `DATABASE_URL` | Neon **pooled** URL | Neon branch pooled URL | Set automatically by the Neon integration |
| `DATABASE_URL_UNPOOLED` | Neon direct URL | Neon branch direct URL | Set automatically by the Neon integration; used for migrations |
| `SECRET_KEY` | new random value | different random value | `python -c "from secrets import token_urlsafe; print(token_urlsafe(64))"` |
| `CLOUDINARY_URL` | same as Render production | same as Render staging | Listing photos stay in Cloudinary; nothing to copy |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | as Render | as Render staging | Gmail app password |
| `LEAD_NOTIFICATION_EMAIL`, `ADMIN_EMAILS` | as Render | as Render staging | |
| `ANALYTICS_MEASUREMENT_ID` | as Render | leave empty | |
| `EMAIL_SUBJECT_PREFIX` | — | `[EmanHomes staging] ` | |
| `DJANGO_SUPERUSER_USERNAME`, `DJANGO_SUPERUSER_EMAIL`, `DJANGO_SUPERUSER_PASSWORD` | only for a fresh database | only for a fresh database | Sensitive. A migrating build creates this admin account if it does not exist and never changes an existing one. Delete the variables after the first login |
| `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS` | leave unset (defaults cover emanhomes.com) | leave unset | Vercel hostnames are added automatically |

Do not set `DEBUG`. Keep every secret in Vercel only, never in the repository.

## Step 1: Rehearse on staging (no production impact)

1. **Neon:** create project `emanhomes` in `aws-eu-west-2`, Postgres 16 or newer. Its default
   branch `main` becomes production later. Create a branch `staging` from it.
2. **Vercel:** import `kobbyflex00/emanhomes-v2`. Framework preset: Django. Production branch:
   `main`. Add the Neon integration from the Vercel Marketplace and connect it to the
   `emanhomes` Neon project, so preview deployments get their own Neon branch.
3. Copy the **staging** database into the Neon `staging` branch (use the direct URL):
   ```bash
   pg_dump --no-owner --no-acl --format=custom "$RENDER_STAGING_EXTERNAL_URL" > staging.dump
   pg_restore --no-owner --no-acl --dbname "$NEON_STAGING_DIRECT_URL" staging.dump
   ```
4. Deploy the `staging` branch as a Vercel preview with `MIGRATE_ON_BUILD=true` and the Neon
   `staging` branch URLs, then check:
   - `/healthz/` returns `{"status": "ok"}`
   - the home page, listings, a property page, `/static/...` CSS and images all load
   - an enquiry saves in admin and its notification email arrives
   - admin login works and a photo upload lands in Cloudinary
   - the page source has `noindex, nofollow` and `/robots.txt` disallows crawling
   - the build log shows `collectstatic`, `migrate` and `createcachetable` ran

## Step 2: Production cutover (needs a go-ahead from Eman Homes)

Pick a quiet time. The data copy takes minutes; DNS can take up to a few hours to reach everyone.

1. **Backup:** take a fresh dump of Render production and store it privately (see
   `docs/operations.md`). Confirm Render's own backups are current.
2. **Freeze edits:** ask staff not to edit listings in admin until the cutover is finished.
3. **Copy data** into the Neon `main` branch over the direct URL:
   ```bash
   pg_dump --no-owner --no-acl --format=custom "$RENDER_PROD_EXTERNAL_URL" > prod-$(date +%Y%m%d-%H%M).dump
   pg_restore --no-owner --no-acl --dbname "$NEON_MAIN_DIRECT_URL" prod-YYYYMMDD-HHMM.dump
   ```
   Compare row counts for `core_property`, `core_contactmessage`, `core_article` and
   `auth_user` between the two databases.
4. **Deploy** `main` to Vercel production. The build runs `migrate` (normally a no-op) and
   `createcachetable`. Test everything from the Step 1 checklist on the production
   `*.vercel.app` URL. That URL stays noindex.
5. **Domain:** add `emanhomes.com` and `www.emanhomes.com` to the Vercel project and update the
   DNS records as Vercel instructs. Keep the same canonical host as today.
6. **Catch stragglers:** until DNS has fully moved, some visitors still reach Render. After
   about 24 hours, export any enquiries Render received after the dump time and add them in
   Neon:
   ```sql
   SELECT * FROM core_contactmessage WHERE created_at > '<dump time, UTC>';
   ```
7. **Re-verify** Google Search Console, UptimeRobot (`/healthz/`) and an end-to-end enquiry on
   the live domain.

## Rollback

Until Render is shut down, rolling back is a DNS change: point `emanhomes.com` back to Render.
Enquiries made on Vercel in the meantime must then be copied back the same way (step 6, in
reverse). Keep Render production running, untouched, for at least one week after cutover.

## After a stable week

- Suspend the Render web services, then delete the Render databases once the final dumps are
  stored safely.
- Update `CLAUDE.md`, `README.md`, `docs/operations.md` and `docs/staging-deployment.md`:
  Vercel replaces Render, Neon branches replace the staging database, and rollback becomes
  "Instant Rollback" in Vercel plus Neon's point-in-time restore.
- Remove `render.staging.yaml`, `build.sh` and the Render-only settings branches.
- Neon's Free plan suspends idle compute (cold start of a few hundred ms on the first visit
  after idle). For production, consider the Launch plan, which can disable suspension and
  keeps a longer restore window.
