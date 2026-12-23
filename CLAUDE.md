# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Skillifly is a Django 5.2 / Python 3.13 portfolio-builder SaaS for video editors. Users build a
portfolio, pick a theme, and publish at `skillifly.cloud/<username>` or a custom domain. Fully
bilingual (English + Arabic RTL `/ar/...` twins). A broader guide lives at `../AGENTS.md`.

## Commands

The virtualenv lives one level up, outside this repo (`D:\skillifly_dev\venv`). Run from this directory:

```powershell
D:\skillifly_dev\venv\Scripts\python.exe manage.py runserver     # open http://lvh.me:8000, NOT localhost
D:\skillifly_dev\venv\Scripts\python.exe manage.py migrate
D:\skillifly_dev\venv\Scripts\python.exe manage.py test          # all tests
D:\skillifly_dev\venv\Scripts\python.exe manage.py test payments # one app
D:\skillifly_dev\venv\Scripts\python.exe manage.py test core.tests.SomeTestCase.test_method  # single test
D:\skillifly_dev\venv\Scripts\python.exe manage.py provision_ssl # custom-domain SSL (old VPS only)
```

There's no lint or typecheck config. Verify changes with `manage.py test`. In dev, Celery runs
eagerly (`CELERY_TASK_ALWAYS_EAGER` defaults to `DEBUG`), so you don't need Redis or a worker.
Don't read `.env`. Settings are env-driven, and `.env.example` lists the variables.

## Architecture

**All models live in `core/models.py`**, even when another app uses them. The `models.py` files in other apps
(`portfolios`, `school`, `agent`, …) are intentionally empty. Put new models in `core` and
generate migrations there.

**URL order matters** (`skillifly/urls.py`): admin → allauth → ckeditor5 → `payments` → `builder/` →
`analytics` → `core` → `school` → `agent/` → **`portfolios` last**, because it holds the
`<username>/` catch-all. Any new top-level route must be registered before `portfolios`, or it
will be swallowed as a username.

**Middleware pipeline** (`core/middleware.py`, in order), which shapes how requests resolve:
1. `LocalhostRedirectMiddleware`: in dev, redirects `localhost` → `lvh.me` (cookies are scoped to `.lvh.me`).
2. `CustomDomainMiddleware`: rewrites `path_info` so a custom domain serves its owner's
   portfolio. Routing must never block on verification. `is_active` only gates SSL/canonical display.
3. `SubdomainRoutingMiddleware`: `blog.*` hosts switch to `skillifly/blog_urls.py`.
4. `LanguagePreferenceMiddleware`: `skillifly_lang` cookie and EN↔AR redirects via `ROUTE_MAP`.
   When you add a user-facing page, add both the EN and `/ar/` routes plus a `ROUTE_MAP` entry.
   Arabic templates set `is_arabic_page` and `dir="rtl"`.
5. `DynamicCsrfTrustedOriginsMiddleware`: injects active custom domains into `CSRF_TRUSTED_ORIGINS`.
6. `UpdateLastSeenMiddleware`.

**Apps:** `core` (landing, auth, dashboard, admin dashboard, themes, SEO, custom domains, affiliates),
`portfolios` (public rendering + `/preview/<theme>`), `builder` (formset-based editor + AJAX),
`payments` (Fawaterk, manual InstaPay/Vodafone Cash receipts verified by Gemini, coupons),
`blog`, `analytics`, `school` (`/school/<slug>/` pages for students/videos with ratings and comments),
`agent` (`/agent/` AI chat assistant that edits the user's portfolio through function-calling
tools in `agent/tools.py`, with snapshots and undo).

**AI layer:** `core/ai.py` is provider-agnostic. It tries Groq first, falls back to Gemini, and then
to deterministic templates. Placeholder or missing keys degrade silently. Generated copy is
grounded in real portfolio data (`portfolio_payload`). `agent/services.py` builds on it.

**Theme system:** a theme's name and category resolve to
`templates/portfolios/<category>/<category>_<theme_name>.html`, falling back to
`portfolios/developer/developer_minimal.html`. Each video_editor theme has `_reels`, `_long`,
`_detail`, and `_category` variants. Templates are large, self-contained files with inline JS. The
reels/long templates duplicate shared JS that must stay in sync across themes (the workspace-root
`patch_reels*.py` / `patch_themes.py` scripts show how bulk edits were done). A new theme needs
templates plus `Theme`/`Category` DB rows. `/preview/<theme>` renders the auto-seeded mock user
`alex_mercer` via `get_or_create_mock_user()`.

**Payments and visibility:** prices live in `payments/pricing.py` (monthly 99 EGP/30d, `pro_annual` 799 EGP/365d,
`storage_10gb` = 10 extra videos, 100 EGP/365d; past prices in `PAST_PRICES`; templates use `{% load pricing %}`). Legacy `pro_monthly` rows may
still exist. Extra videos are a `StoragePack`, never a `UserPayment`, because the latest `UserPayment` decides visibility. `UserPayment.is_active` means
paid and still within the plan's day window. `preview_view` automatically flips a profile to private when
the latest payment has lapsed (the mock user is exempt). `SKILLIFLY_COUPON_CODE` bypasses payment.

**Visitor Insights** (`/dashboard/analytics/`, paid plans, one bilingual template): `static/js/sf_analytics.js` posts to `/api/track/`
and is loaded only through `templates/seo/tracker.html` (already inside `seo/portfolio_seo.html`; never add it to a theme again, a test
checks every theme has it once). One visit = one tab; `visitor_id` recognises a returning browser. Not counted: bots, `?embed=1` previews,
the owner (signed in, or any browser that opened Insights). `analytics/insights.py` computes the page, `analytics/sources.py` names the
source: rows with an empty `landing_page` are older and hold the portfolio's own URL in `referer`. Event types: `project_click`,
`video_watch`, `contact_click`. Bump `?v=` in `tracker.html` when the script changes.

**Custom domains** (`/dashboard/domain/`, `core/domains.py`): a domain works when its DNS points at Vercel **and** it is on our Vercel
project. With `VERCEL_API_TOKEN` the page adds it, shows the exact record and checks it on every visit; the daily cron rechecks all
of them and keeps `CustomDomain.is_active` true to life. Without the token only DNS is checked: run `vercel domains add <domain> skillifly`
and tick "is active" in the admin. `provision_ssl` is for the old VPS only. Tests: `core.test_domains`.

**Uploaded videos (R2, annual plan only):** `core/r2_video.py` (signed links, multipart upload, delete) and
`core/video_access.py` (who may play, 60-day countdown after the annual plan ends, cleanup). The bucket
(`R2_VIDEO_BUCKET`, empty = uploads off) is private: the browser PUTs parts with signed links and visitors stream with
signed links, so nothing plays once we stop signing. The limit is a count of videos, not bytes (`CustomUser.video_quota`:
`VIDEO_ANNUAL_VIDEOS` = 10, plus 10 per running pack, plus `Profile.extra_videos`); each upload is at most 500 MB and
15 minutes (`VIDEO_MAX_UPLOAD_BYTES`, `VIDEO_MAX_DURATION_SECONDS`). R2 does not transcode: `static/js/video_prepare.js` makes a 1080p
H.264 MP4 under the size cap in the uploader's browser (WebCodecs, so it needs HTTPS; on `http://lvh.me` only web-ready MP4s work).
Every Video Editor theme plays uploads; a new one must include `templates/portfolios/common/r2_player.html` on its
`_reels` and `_detail` pages (a test checks). An upload hangs off `Video.project` and never overwrites `Project.url`. Vercel Cron calls
`/tasks/video-cleanup/` daily (needs `CRON_SECRET`); by hand: `manage.py clean_uploaded_videos --dry-run`.
When a `StoragePack` ends, the newest videos over the count are deleted after 60 days (`purge_overflow`).
`core/cloudflare_stream.py` only serves old `storage='stream'` rows. Tests: `core.test_r2_video`.

## Deployment

There are two deployments. **Vercel** (`vercel deploy --prod` from this folder; project `skillifly`,
region `fra1`, Neon Postgres via `DATABASE_URL`, media in Cloudflare R2): `vercel.json`, `.vercelignore`,
`.python-version`, `vercel_build.py` (runs `migrate` on a production build). Vercel installs
`requirements.txt`; the VPS and dev PCs use `requirements-vps.txt` (adds mysqlclient, gunicorn, Playwright).
`settings.ON_VERCEL` switches host-only cookies, no log file, inline Celery tasks and `*.vercel.app` as a
main host. The project folder is read-only there and request bodies are capped at 4.5 MB.

The original production runs on an Ubuntu VPS with Gunicorn (unix socket) behind Nginx, systemd, certbot, and WhiteNoise.
The app lives in `/var/www/skillifly` (media in `/var/www/skillifly/media`). The DB comes only from
`DATABASE_URL` (`postgresql://` for Neon, `mysql://` for the old VPS MySQL, `sqlite:///`; no URL = local
`db.sqlite3`, refused when `DEBUG=False`). Uploads go to `MEDIA_STORAGE=local|r2`: with `r2`, public files are in
an R2 bucket behind `R2_MEDIA_DOMAIN` and payment receipts in a private bucket (`STORAGES["private"]`,
`core/storage.py`). `copy_media_to_r2` fills the buckets. See `MIGRATION_NEON_R2.md` and `README_PROD.md`. Never commit
`.env`, `db.sqlite3`, `media/`, `staticfiles/`, or `logs/`.
