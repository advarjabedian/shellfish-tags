# The tag reader and its accuracy test

## How a tag is read

`tags/reader/claude.py` sends one photo per request to the Claude API and gets back JSON that
matches a fixed schema (one entry per field in `tags/reader/fields.py`, plus `tag_type` and
`uncertain_fields`). Before sending, the photo is turned upright and shrunk to 2,048 px on its
long side (`tags/reader/images.py`). What comes back is cleaned in `tags/reader/normalize.py`:
dates to YYYY-MM-DD (US month-first), state names to two-letter codes, unreadable dates moved
to "Other writing" and flagged.

The prompt tells the model to copy what is written, flag anything hard to read, and leave a field
empty rather than guess, because a wrong harvest area or certificate number sends a recall
traceback to the wrong place.

Settings (environment variables):

| Setting | Default | What it does |
|---|---|---|
| `TAG_READER_MODEL` | `claude-opus-5-5` | Model that reads tags |
| `TAG_READER_EFFORT` | `medium` | `low` / `medium` / `high` / `xhigh` / `max` |
| `TAG_READER_BACKEND` | `claude` | `fake` returns a made-up reading with no API call |
| `ANTHROPIC_API_KEY` | none | The Claude API key |

The default model is the most capable one at a moderate price. The accuracy test below is how to
decide whether a cheaper model (`claude-haiku-5-5` costs about a thirtieth as much per tag) reads
well enough.

## Running the accuracy test

Real tag photos never go into git: `data/tag_photos/` and `data/eval/` are in `.gitignore`.
Use the company's photos only with its written permission.

1. Put the photos in `data/tag_photos/` (subfolders are fine).
2. Read them. This makes paid API calls and asks before it starts:

   ```
   python manage.py read_tags data/tag_photos --truth-template data/eval/truth.csv
   ```

   Results go to `data/eval/results.csv`. An interrupted run can be started again; it skips what
   is already read and retries what failed.
3. Open `data/eval/truth.csv` beside the photos and correct every cell to what the tag really
   says. Leave a cell empty when the tag does not carry that field. This is the slow part, and the
   whole test is only as good as it. Until it is corrected, the score measures the reader against
   itself.
4. Score:

   ```
   python manage.py score_tags
   ```

   This prints, per model and per field, how often the reader was right when the field was on
   the tag, how often it filled in a field that was not there, and what each tag cost. Every
   disagreement is listed in `data/eval/mismatches.csv`.
5. To compare models, read the same photos with each and score again:

   ```
   python manage.py read_tags data/tag_photos --models claude-opus-5-5,claude-sonnet-5-5,claude-haiku-5-5
   python manage.py score_tags
   ```

## Making an answer sheet

Score against tags a person has checked, never against what a reader said. Put the photos (one tag
each) in a git-ignored folder under `data/tag_photos/`, write `data/eval/truth.csv` with one row
per tag and the six traced fields, mark each row checked once a person has compared it with the
photo, then run `read_tags` and `score_tags` as above. Only checked rows are scored. Results so
far are in `docs/accuracy.md`.

Once the app is in use, `python manage.py score_confirmed` gives the same report from real use:
what the reader first said against what people confirmed. It flatters the reader if people
confirm without looking, so the hand-checked test is the stricter number.

## What the numbers mean for selling

The two numbers that matter most are accuracy on harvest date, harvest area and certificate
number (the fields a recall is traced by) and the "invented" rate (a reader that fills in a
missing field hides a defective tag). A claim like "tested on 1,000 real tags, harvest date right
99% of the time" should only be made from a corrected truth file.

## Checks after the read, and when a tag needs a person

`tags/reader/checks.py` runs on every reading. It puts back letters read as digits in harvest-area
codes ("Totten Inlet - 17" is I7, "Eld Inlet - E1701" is EI701, "PE 31" is PE 3I), checks the
harvest date against lot numbers that encode it (6306008.WS10... is day 306 of 2026; this held on
114 of 114 checked tags), and moves receiving numbers out of the lot field.

A tag goes to a person only over the fields a recall is matched on (`TRACE_KEYS` in
`fields.py`): harvest dates, state, area, harvester number and certificates. Doubt about the lot,
address, quantity, other writing or a cut-off shellfish name is shown but does not hold the tag,
and federal-waters areas ("FED 526") need no state.

Results on the 191-tag hard set (instructions 2026-11-22.3 with the checks), 21 November 2026:
87% of checked tags need no review (33% under the first rules); tags with every scored field
right 91.6% (75.9% on the first run); fields right 98.2%; values invented 0.4%; 2.2 cents a tag.
The tags filed without review differ from the answer sheet on 4 of 159, none of them a harvest
date, area or certificate misread. On the fresh 182-tag set, replaying the earlier instructions'
readings through the new rules gives 86% needing no review.
