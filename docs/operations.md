# Operations guide

How to keep emanhomes.com healthy: alerts, monitoring, backups and recovery. The site runs on Vercel with a Neon PostgreSQL database (see [`vercel-neon-migration.md`](vercel-neon-migration.md)).

## Error alerts

When the live site hits an unexpected server error (HTTP 500), Django emails the details to the addresses in `ADMIN_EMAILS`. If that is not set, it uses `LEAD_NOTIFICATION_EMAIL`. The email subject starts with `[EmanHomes] ERROR`.

- "Page not found" (404) responses are not emailed. They appear in the Vercel logs only.
- Alerts are sent through the same Gmail account as enquiry notifications. If Gmail itself is failing, check the Vercel logs instead.
- Previews use their own subject prefix (`EMAIL_SUBJECT_PREFIX`), so their alerts are easy to tell apart.

**What to do with an alert:** in Vercel, open the `emanhomes` project → **Logs**, filter to Production around the time in the email and look for the matching traceback. One-off errors can be noted and fixed in the next release. Repeated errors on the same page need a fix straight away.

## Uptime monitoring (recommended)

Vercel does not tell you when the site or database is down. Set up a free external monitor:

1. Create a free account at a monitoring service such as UptimeRobot or Better Stack.
2. Add an HTTP monitor for `https://emanhomes.com/healthz/`, checking every 5 minutes.
3. Expect status `200` and the text `"ok"`.
4. Send alerts to the company email or phone.

`/healthz/` checks both the web server and the database connection.

## Database backups

Production data is on the Neon `main` branch. Previews use a separate Neon branch, so testing never touches production data.

- **Point-in-time restore:** Neon can restore a branch to any moment inside its restore window (short on the Free plan, longer on paid plans). Check the window in the Neon console under the project's settings.
- **Before every release that includes a data-changing migration**, create a restore point: in the Neon console, create a branch from `main` named after the release (for example `before-2027-01-10`). Delete it once the release is confirmed good.
- **Occasional off-site copy:** take a manual export and store it somewhere private and access-controlled, for example the company Google Drive. Never put it in the code repository.

```bash
# Use the Neon main branch's direct connection string (keep it private).
pg_dump --no-owner --format=custom "$NEON_DIRECT_URL" > emanhomes-$(date +%Y%m%d-%H%M).dump
```

**Test a restore at least once**, into a new empty Neon branch, never production:

```bash
pg_restore --no-owner --clean --if-exists --dbname "$TEST_BRANCH_DIRECT_URL" emanhomes-YYYYMMDD-HHMM.dump
```

## Media (listing photos)

Listing photos are stored in Cloudinary, not on Vercel. They survive redeploys and are not part of the database backup. Cloudinary keeps uploaded files until they are deleted. Keep the original photos as well (for example in Google Drive) in case a file is deleted by mistake.

After changing `CLOUDINARY_URL`, upload a test photo on a preview, or run `python manage.py check_media_storage` with that value set.

## Rolling back a bad release

1. In Vercel, open the `emanhomes` project → **Deployments**, choose the previous good production deployment → **Instant Rollback**.
2. If the bad release included a migration, check whether the previous code can run against the new schema. Our migrations only add columns with database defaults, so it normally can. If the data itself needs restoring, restore from the release's Neon restore point or with point-in-time restore.
3. Fix the problem on a branch, check its preview and merge to `main` as usual.

## Search engines

- `SITE_URL` (default `https://emanhomes.com`) is used for canonical links, share previews and structured data.
- Every Vercel preview, any `*.vercel.app` address, and any deployment with `SITE_NOINDEX=true`, is marked noindex and its `robots.txt` disallows crawling. Only the real domain appears in Google.
- Google Search Console is verified with the HTML-tag method. The code is the default for `GOOGLE_SITE_VERIFICATION` in settings. If Google issues a new code, set that variable for Production in Vercel. Do not remove the tag, because Google re-checks it.
- Submit `https://emanhomes.com/sitemap.xml` in Google Search Console once, then check it there occasionally.
