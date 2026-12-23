# Moving production to Neon (database) and Cloudflare R2 (media)

Status 2026-11-26: the VPS subscription ended and the server is off, so skillifly.cloud is being
pointed at the Vercel + Neon + R2 site described below. The last export from the VPS is from
2026-11-25 17:41 UTC; anything created on the old site after that is only on the VPS disk (it comes
back only if the VPS is renewed). The phases further down describe switching the VPS itself and are
kept for reference only.

**Live since 2026-11-26 evening.** The owner switched the domain's nameservers to Vercel
(`ns1/ns2.vercel-dns.com`), so **Vercel DNS is now where every record for skillifly.cloud lives**
(`vercel dns ls skillifly.cloud`, `vercel dns add ...`). The Hostinger mail records were recreated
there (MX, SPF, three DKIM CNAMEs, DMARC, autodiscover/autoconfig, Google site verification); the
old values are saved in `D:\skillifly_dev\backups\2026-11-25_for-vercel\old_dns_records.txt`.
`skillifly.cloud`, `www` and `blog` serve from Vercel with certificates; `SITE_BASE_URL` is set.
The A/CNAME values below only matter for domains that keep their DNS elsewhere (users' custom domains).

**One address for sign-in.** On the VPS cookies were shared across `*.skillifly.cloud`; on Vercel
they are bound to the exact host (so `*.vercel.app` works too). To keep everyone on one sign-in,
`vercel.json` redirects `www.skillifly.cloud` to `skillifly.cloud` (308, path and query kept).
`blog.skillifly.cloud` is public pages and keeps its own cookies.

**Google sign-in.** The code exchange with Google once stalled past allauth's 5 second limit and
showed "Third-Party Login Failure". `SkilliflySocialAccountAdapter` now retries a stalled or dropped
connection (`get_requests_session`), `SOCIALACCOUNT_REQUESTS_TIMEOUT` is 8 seconds, and every failed
social sign-in is logged as `social login failed: ...` (logger `core.social`, no secrets). Read it
with `vercel logs --since 1h --query "social login failed" --expand`.

**Domain move.** Attached to the Vercel project: `skillifly.cloud`, `www.skillifly.cloud`,
`blog.skillifly.cloud`, and the two user custom domains that pointed at the VPS
(`ahmed-medhat.site`, `obidaamin.com`). DNS to set at the registrar: `@` A `216.198.79.1`; `www`
and `blog` CNAME `923a2e2832fc1b2c.vercel-dns-017.com`. Leave the MX records (Hostinger mail)
alone. Custom-domain owners must point their domain at the same Vercel address. Once the domain
is live, set on Vercel: `FAWATERK_*` and `CLOUDFLARE_STREAM_API_TOKEN` (held back while the VPS was
the live site), `SITE_BASE_URL=https://skillifly.cloud`, and a new Gemini key.

## The Vercel copy

| | |
|---|---|
| Vercel project | `skillifly` in team `ahmeds-projects-f76bf069`, function region `fra1` (Frankfurt) |
| Database | Neon project `skillifly-db` (Frankfurt), created through the Vercel Marketplace; Vercel injects `DATABASE_URL` |
| Media | R2 buckets `skillifly-media` (public, `pub-9a59e91336944d3c911626db26b62999.r2.dev`) and `skillifly-private` (receipts, never public), location hint Western Europe |
| Deploy | `vercel deploy --prod` from this folder (the GitHub repo is **not** connected, so pushes do not deploy) |
| Migrations | `vercel_build.py` runs `migrate` during a production build |

Why Frankfurt and not Singapore: the VPS is in Singapore, but the Vercel copy does not use the VPS,
and the users are in Egypt, so the function and the database sit together in Frankfurt.

**How the code knows it is on Vercel** (`ON_VERCEL` in `settings.py`, from Vercel's `VERCEL=1`):
cookies are bound to the exact host (a `.skillifly.cloud` cookie is refused on `*.vercel.app`), no
log file (read-only disk), Celery tasks run inline, `*.vercel.app` hosts are the main site and not a
custom domain. `vercel.json` sends `X-Robots-Tag: noindex` on `*.vercel.app` so Google does not
index a duplicate of skillifly.cloud. `requirements.txt` is what Vercel installs;
`requirements-vps.txt` adds the MySQL driver, gunicorn and Playwright for the VPS and dev PCs.

**The two sites do not share data.** A sign-up, payment or upload on one does not appear on the
other. The Vercel copy is a snapshot of production, last refreshed 2026-11-25 17:41 UTC. To refresh
it again (and always right before pointing skillifly.cloud at Vercel), from
`D:\skillifly_dev\backups\scripts`, with a new folder name each time:

1. `ssh ... root@host BK_NAME=skillifly-backup-YYYYMMDD-syncN bash -s < 36_sync_export.sh`, then `scp`
   that folder into a new local folder and set `SYNC_DIR` to it. Read-only on the site.
2. `python 19_neon_load.py --replace`: empties and reloads Neon in one transaction (the site sees the
   old copy or the new one, never an empty database), original ids kept. About two minutes.
3. `python 20_compare_neon.py`: must end with `NEON_COPY_VERIFIED` (every table and column against
   MySQL, every field of every row against the export).
4. Media: `python r2-copy-worker/make_config.py`, `wrangler deploy` in that folder,
   `python 26_worker_copy.py` (must end with `R2_COPY_VERIFIED`: size and MD5 of every file), then
   `wrangler delete --name skillifly-media-copy`. Files go VPS → Cloudflare directly; this PC's
   upload (~14 KB/s) is far too slow for media.

**Media state (since 2026-11-26): full R2.** Vercel has `MEDIA_STORAGE=r2` and the R2 keys (token
`skillifly-vercel`, Object Read & Write on the two buckets; a copy of the keys is in
`D:\skillifly_dev\backups\secrets\r2.env`, set on Vercel with `python 21_vercel_env.py --r2`).
Checked with `37_r2_mode_check.py`: signed receipt links (one hour), writes to both buckets,
thumbnails generated by the Vercel function and stored in R2, review avatars. `vercel.json` keeps one
redirect, `/media/...` → the public bucket, so any old `/media/` link still resolves.

**Vercel passes the request path percent-encoded.** Gunicorn decodes `/%D9%8A.png` before Django
sees it; Vercel's Python runtime does not, so every URL with an Arabic file name (41 images) or any
escaped character returned 404. `skillifly/wsgi.py` uses `PathDecodingWSGIHandler` when `VERCEL` is
set (tests in `core.test_vercel`). If a path-related 404 shows up only on Vercel, look there first.

**Update 2026-11-26:** after skillifly.cloud moved to Vercel, the owner approved sending
`FAWATERK_*` and `CLOUDFLARE_STREAM_API_TOKEN` (`python 21_vercel_env.py --live-keys`); they are
set and deployed. `KASHIER_*` is not used by the code. The paragraph below is the earlier reasoning.

**Held back on purpose** (set them in Vercel only when the domain moves, `vercel env add NAME production`):
- `FAWATERK_*`, `KASHIER_*`: real payments. Their webhooks still go to the VPS, so a payment made on
  the copy would take money and never activate the plan.
- `CLOUDFLARE_STREAM_API_TOKEN`: the copy plays the same Cloudflare Stream videos as the live site;
  with the token, deleting a video on the copy would delete it for the live site too.

**Limits on Vercel to know about**
- A request body is limited to 4.5 MB, so an image upload larger than that is refused (on the VPS
  Nginx allowed more). Video uploads go straight to Cloudflare Stream and are not affected.
- No certbot: users' custom domains are added to the Vercel project by `core/domains.py` (needs
  `VERCEL_API_TOKEN`); `provision_ssl` does nothing there.
- No scheduled jobs are set up (nudge emails stay on the VPS only, so nobody gets them twice).
- The `r2.dev` media address is Cloudflare's development address (rate-limited). For real traffic
  connect a custom domain to the bucket (needs a domain on Cloudflare) and set `R2_MEDIA_DOMAIN`.
- Google sign-in on the `vercel.app` address needs that address added as an authorised redirect URI
  in the Google Cloud console.

**Uploaded videos (added 2026-12-17).** Third bucket, `skillifly-videos` (Western Europe, no public address). CORS
allows `PUT` from `https://skillifly.cloud` and `http://lvh.me:8000` and exposes `ETag`; any other address the upload
page is opened on must be added there. To switch uploads on: give the R2 token Object Read & Write on this
bucket too, then set `R2_VIDEO_BUCKET=skillifly-videos` and `CRON_SECRET` on Vercel and deploy (runs migration
`core.0093`).

---

Written 2026-11-25 (VPS switch plan, not carried out):

## Rules for the whole move

- **Nothing on the VPS is deleted.** The MySQL database, `/var/www/skillifly/media` and the
  old configs stay where they are, as the way back.
- Every phase ends with a check. Nothing goes to the next phase until the check passes and
  the owner says go.
- Secrets (Neon URL, R2 keys, MySQL password) are typed into the server `.env` by the owner,
  never by Claude and never into git.
- Full backup taken 2026-11-24 and verified: `D:\skillifly_dev\backups\2026-11-24_pre-neon-r2\`
  on the PC and `/root/skillifly-backup-20261124/` on the VPS.

## What we know about production

| | |
|---|---|
| Server | Hostinger VPS in **Singapore**, Ubuntu 25.10, app in `/var/www/skillifly`, `skillifly.service` (gunicorn, runs as root) |
| Database today | MySQL 8.4, database `skillifly`, about 9 MB in 66 tables (247 users, 430 projects, 184 payments) |
| Media today | `/var/www/skillifly/media`, 659 MB in 1,545 files (receipts 9 MB, thumbnails 119 MB) |
| Same server also runs | KEMET (`kemet.service`) and `skillifly_staging`: not touched |
| DNS for skillifly.cloud | Hostinger (`dns-parking.com`), **not Cloudflare** (matters for R2, see phase 0) |
| Server `.env` today | `DATABASE_URL` is set but **broken** (the `#` in the password cuts it off); the old code ignored it and used a password written in `settings.py`. The new code reads `DATABASE_URL`, so it must be fixed before the new code goes live (phase 1). |

Measured from the VPS: Neon's AWS Singapore region is 3 ms away, Frankfurt 157 ms. **Pick Singapore.**

## What changed in the code

- `settings.py` builds the database only from `DATABASE_URL` (`postgresql://`, `mysql://`, `sqlite:///`),
  refuses a broken URL with a clear error, and refuses to start production without one (no silent
  empty SQLite). The hard-coded MySQL password is gone from the file. Neon's pooled endpoint
  gets `DISABLE_SERVER_SIDE_CURSORS` and SSL automatically.
- `MEDIA_STORAGE=local|r2`. With `r2`: public uploads in one bucket served from the media domain,
  **payment receipts in a separate private bucket** (`core/storage.py`, migration `core.0092`,
  which changes no table). Today receipts are publicly reachable at `/media/receipts/...`; after
  the move only admins get links, which expire after an hour.
- Thumbnails (`/image-thumb/...`): on R2 the browser is redirected to the stored thumbnail
  instead of the VPS streaming it.
- `python manage.py copy_media_to_r2`: copies the media folder into the buckets, never
  overwrites or deletes, re-runnable, verifies every file by size at the end (`--dry-run`,
  `--verify-only`).
- New packages: `psycopg[binary]`, `django-storages[s3]`, `boto3` (pinned in `requirements.txt`).
- Tests: `core.test_storage_config`.

Rehearsal done on the PC: the production export loads into a fresh database with the new code,
and all 62 data tables match MySQL row for row. No case-duplicate emails/usernames, no NUL
characters (both would trip Postgres).

---

## Phase 0: accounts (owner)

**Neon**
1. Create a project, Postgres 17, region **AWS Asia Pacific (Singapore)**.
2. Copy the **pooled** connection string (host contains `-pooler`).
3. Plan: the free plan suspends the database after 5 idle minutes, so the first visitor after a quiet
   spell waits about a second. For a paid product, consider the paid plan with suspend turned off.

**Cloudflare R2**
1. Enable R2 (Cloudflare asks for a payment method; 10 GB storage and all downloads are free).
2. Create two buckets, location hint **Asia-Pacific**: `skillifly-media` and `skillifly-private`.
   Never make `skillifly-private` public.
3. R2 → Manage API tokens → *Object Read & Write*, limited to those two buckets. Keep the
   Access Key ID and Secret.
4. A public address for `skillifly-media`. Choose one:
   - **A (recommended): move skillifly.cloud DNS to Cloudflare (free plan).** Cloudflare copies the
     existing records; check every record (A, MX, TXT for SPF/DKIM/DMARC, `blog`, `www`) is there and
     set them to *DNS only* (grey cloud) so nothing about the site changes. Then change the nameservers at
     Hostinger. After that, connect `media.skillifly.cloud` to the bucket. Users' own custom domains
     point at the VPS IP and are unaffected.
   - **B: a separate small domain bought on Cloudflare** (e.g. a `skillifly-cdn` domain), used only
     for media. No change to the main domain.
   - Not for production: the `r2.dev` address (rate-limited, not cached).

## Phase 1: deploy the new code, no change in behaviour (no downtime)

Site keeps using MySQL and local media. Purpose: get the new code live safely and make the
`.env` correct.

1. **Owner** edits `/var/www/skillifly/.env`:
   - `DATABASE_URL=mysql://skillifly_user:PASSWORD@127.0.0.1:3306/skillifly`, with every `#` in the
     password written as `%23`. Keep a commented copy of this line: it is the rollback line.
   - Add `MEDIA_STORAGE=local` and the `R2_*` lines from `.env.example`.
2. **Claude** (after the owner OKs the push): push the commit, then on the VPS
   `git pull --ff-only`, `venv/bin/pip install -r requirements.txt`.
3. Pre-flight while the old code is still serving: `manage.py check`, a database connection test,
   `manage.py migrate --plan` (must list only `core.0092`). If anything fails:
   `git checkout a30acb0` and stop. The running site was never restarted, so it is unaffected.
4. `manage.py migrate` (0092 changes no table), `systemctl restart skillifly`, then check
   home page, sign-in, a portfolio, an image, the admin.

## Phase 2: copy media to R2 (no downtime)

1. `manage.py copy_media_to_r2 --dry-run` (expect about 1,545 files, 25 of them receipts for the private bucket; a few more if people uploaded since 2026-11-24).
2. `manage.py copy_media_to_r2`, which ends with `OK: every local file is in R2 with the same size`.
3. Check: a public image opens at `https://<media domain>/projects/...`; a receipt path on the media
   domain does **not** open.

## Phase 3: Neon dress rehearsal (no downtime)

1. Fresh export on the VPS (`dumpdata` as in `backups/scripts/02_backup.sh`).
2. In Neon create a branch `rehearsal`. With `DATABASE_URL` pointing at that branch for these
   commands only: `migrate`, `loaddata`, compare every table's row count with MySQL.
3. Check timing of a few pages pointed at the branch from the VPS.
4. Delete the branch in Neon (owner).

## Phase 4: cutover (about 10 minutes down, at a quiet hour)

1. Announce a short maintenance window. `systemctl stop skillifly` (and the nudge timer if enabled).
2. New backup into a new folder: `mysqldump` + `dumpdata`. This time **include sessions**, so users stay
   signed in.
3. `copy_media_to_r2` again (uploads only files added since phase 2).
4. Load into Neon's main branch: `migrate`, `loaddata`, compare all row counts with MySQL.
   Any difference: stop, start the service again on MySQL, nothing lost.
5. **Owner** edits `.env`: `DATABASE_URL=` the Neon pooled URL (keep the MySQL line commented),
   `MEDIA_STORAGE=r2`.
6. `systemctl start skillifly`. Check: home, sign in, a portfolio with images (images now come from
   the media domain), upload a picture in the builder, `/manage/receipts/` opens a receipt via a
   signed link, a payment page, the blog.
7. Watch `journalctl -u skillifly -f` and the error log for an hour.

## Rollback

Any time: put the commented MySQL `DATABASE_URL` back, `MEDIA_STORAGE=local`,
`systemctl restart skillifly`. The site is exactly as before the cutover.

Catch: anything created after the cutover (new users, payments, uploads) is only in Neon/R2. So
decide within the first hour or two. After that, fix forward. Copying back means a `dumpdata` from
Neon, plus the new files from R2.

## Afterwards (owner decides, nothing automatic)

- After a quiet week: Nginx `/media/` can redirect to the media domain (old links in emails keep
  working); receipts there should return 404.
- Rotate the MySQL password and the root SSH password (both were in git / chat).
- Remove the migration SSH key from `/root/.ssh/authorized_keys` if you no longer want Claude access.
- Only much later, and only if you want: remove MySQL and the local media copy.
