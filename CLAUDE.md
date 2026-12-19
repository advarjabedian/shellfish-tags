# Shellfish tags (working name)

A web app for US certified shellfish dealers, and later restaurants. A worker photographs the
tag on each container of oysters, clams or mussels they receive (or uploads a picture); Claude
reads the fields; a person checks and confirms; the app keeps the receiving log the rules
require and checks it against recalls. A free public closure-and-recall alert brings dealers in.
Built by Arev (`advarjabedian`). The product name is not chosen yet; check trademarks before
picking one.

## Read first

- `docs/private.md`, if it exists: the business notes. It is kept out of the public copy of this
  code, so a checkout without it is the public one.
- `docs/reader.md`: how the reader works, the checks after a read, and how to run the accuracy test.
- `docs/accuracy.md`: the accuracy tests on real tags and what was decided from them.
- `docs/deploy.md`: putting it on Render, email, Stripe, R2.

## What the product claims, and does not

- No US rule lets a photo replace the paper tag. Dealers keep the harvester tag 90 days
  (NSSP Model Ordinance 2023, Ch. X .05 D); restaurants keep tags 90 days in an "approved"
  system (Food Code 3-203.12). The app is the searchable record around the paper. Never write
  "throw the tags away" or "compliant" anywhere in the product or its marketing.
- A dealer's computer transaction record needs the state's approval of the format
  (Ch. X .08 B(5)); no state publishes a procedure, so a dealer shows the export to their own
  inspector.
- FSMA 204 exempts NSSP raw bivalves; it is not a selling point for shellfish.
- Closure and recall information is shown as the agency's statement with its time and a link;
  never say "safe". Alert emails carry the caveat, a postal address and one-click unsubscribe.

## Data

Real tag photos, readings and answer sheets are never committed: they stay in the git-ignored
`data/` folder (`data/tag_photos/`, `data/eval/`, `data/sources/`).

## Code map

- `tags/reader/`: the reader. `fields.py` is the one list of tag fields; `claude.py` holds the
  instructions (bump `PROMPT_VERSION` when they change) and caches them; Opus 5.5 at medium
  effort is the default (`TAG_READER_MODEL`, `TAG_READER_EFFORT`). `images.py` sizes a picture
  up from its header before decoding it (uploads come from strangers); `checks.py` corrects and
  checks a reading after it comes back.
- `tags/models.py`: `TagScan` (one received container: photo, fields, what the reader first said,
  batch, receiving details, 90-day clock) and `Movement` (where it went).
- `tags/views.py`: dashboard, phone-friendly upload (camera or library, several at once), batch
  page, review, receiving log with search and CSV export.
- `tags/demo.py`: the front page's free scans for visitors, capped per browser, per network and
  per day; nothing is stored but a count.
- `tags/jobs.py`: reads run in a background thread; tests set `RUN_JOBS_INLINE`.
- `tags/evalkit.py`, `tags/management/commands/` (`read_tags`, `score_tags`, `score_confirmed`):
  the accuracy test.
- `recalls/`: `Recall` (entered in the admin from each FDA advisory), `matching.py`, recall pages.
- `watch/`: the free alert. `sources.py` reads FL, WA, VA and ME public ArcGIS services;
  `updates.py` records status changes safely; `emails.py` alerts and the weekly digest;
  `fetch_closures` and `send_weekly_digest` run on Render cron. Public pages at `/closures/`.
  A sign-up's states take effect only when the emailed link is clicked.
- `accounts/`: `Company`, `Profile`, `plans.py` (monthly tag allowances; a free trial reads at
  most `TRIAL_TAG_LIMIT`), `billing.py` (Stripe Checkout, portal, webhook), `throttle.py`
  (refuses sign-in after repeated failures). Every query is scoped to `request.company`.
- `leads/` (private repository only): the founder's sales funnel. The app runs the same
  without it (`LEADS_ENABLED` in settings).

## Status

Live at https://shellfishtags.onrender.com on Render (web service, Postgres, two cron jobs;
photos in a private Cloudflare R2 bucket, never given a public URL). Stripe sells two plans:
Starter ($49 a month, 300 tags) and Dealer ($99 a month, 1,500 tags). A paid plan keeps reading
past its tags (up to twice them) and asks to move up. A new account adds a card through Stripe
Checkout before using the app, with the first `TRIAL_DAYS` (30) free once per business. The front
page gives visitors free scans (`/try/`), capped per browser, per network and per day.

## Working rules

- `python manage.py test` before every commit. Tests use the fake reader and local file storage;
  nothing in the suite calls the Claude API, Stripe, R2 or the state services.
- Anything that calls the Claude API for real (`read_tags`) costs money: say how many calls and
  get a yes first.
- Local work: `.venv`, `.env` (git-ignored) with `DJANGO_DEBUG=1`, the Claude key and, optionally,
  R2 settings. SQLite.
- Anything that should not be public goes in `docs/private.md` or a path listed in
  `PRIVATE_PATHS` in `tools/make_public_copy.py`, never in this file or the README.
