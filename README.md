# Shellfish tags

Photograph a shellfish harvest tag, have Claude read it, check it, and keep a searchable
receiving log. Live at **https://shellfishtags.onrender.com** (try a free scan on the front page).

Every container of oysters, clams or mussels a US dealer receives carries a harvest tag, and the
dealer must keep a record of it. Today that record is paper in a box. This app turns a phone
photo of each tag into a structured record (harvest dates, area, harvester and dealer
certificates, lot), flags anything that needs a person, checks the log against FDA recalls, and
exports it for an inspector.

## How the reader works

- **Claude vision, schema-constrained.** Each photo is turned upright, resized and sent to Claude
  with the tag's layout explained in the instructions; the answer must fit a JSON schema (enums,
  no extra fields), and every value is cleaned and length-capped before it is stored.
- **Deterministic checks after the read** (`tags/reader/checks.py`): letters read as digits in
  harvest-area codes are put back, the harvest date is checked against lot numbers that encode it,
  and receiving numbers are moved out of the lot field.
- **A person only where it matters.** A tag goes to review only when there is doubt about a field
  a recall is traced by (harvest dates, area, certificates).
- **Measured, not guessed.** An evaluation harness (`read_tags`, `score_tags`) scores any model
  against a hand-checked answer sheet: fields right, fields invented when absent, every field
  right, seconds and cost per tag. See [docs/accuracy.md](docs/accuracy.md).

Latest result on fresh real tags: 97.7% of fields right, 0.0% invented, about 2 cents a tag; with
the checks, 87% of tags need no human review.

## Also in the app

- Multi-tenant: every query is scoped to the signed-in business; photos are private and served
  only to that business.
- Stripe subscriptions (Checkout, customer portal, signed webhook), monthly tag allowances.
- Recall matching against the receiving log.
- A free public closure alert: state harvest-area closures from public ArcGIS services, change
  detection, confirmed email sign-up, one-click unsubscribe.

Django, PostgreSQL, Cloudflare R2, Stripe, the Anthropic API. Built with Claude Code.

## Run it locally

```
py -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
copy .env.example .env          # then add ANTHROPIC_API_KEY, or set TAG_READER_BACKEND=fake
.venv/Scripts/python manage.py migrate
.venv/Scripts/python manage.py runserver
```

Open http://127.0.0.1:8000/signup/ to create a business and a login.

## Tests

```
.venv/Scripts/python manage.py test
```

The suite uses a fake reader and local storage; nothing in it calls the Claude API, Stripe or R2.

## Accuracy test on your own tags

See [docs/reader.md](docs/reader.md).
