# Accuracy on real tags

How well the reader reads real shellfish tags, how that was measured, and what was decided from
it. The photos come from a commercial receiving dock and were used with the owner's permission;
they, the readings and the answer sheets stay out of git (`data/`).

## The method

1. **A test set from real receiving.** About 1,100 single-tag crops from ordinary deliveries:
   oysters, clams and mussels from Washington, British Columbia, Prince Edward Island,
   Massachusetts, Virginia, Delaware, Mexico and more. Handwritten, stamped, wet, torn and
   faded tags included.
2. **A hand-checked answer sheet.** Each sampled tag is checked field by field against its photo
   on a review page (`make_answer_sheet`, then "Download answer sheet"). Tags that cannot be
   scored (shucked-meat labels, hidden characters) are skipped, not guessed.
3. **Score every reader the same way** (`read_tags`, then `score_tags`) on the six fields a recall
   is traced by:
   - **fields right**, when the field is on the tag;
   - **invented**, when the field is absent but the reader filled it in anyway. This is the
     dangerous error, because it hides a defective tag;
   - **every field right**, per tag;
   - **seconds and cents a tag.**
4. **Check prompt changes on fresh tags.** Instructions tuned on one set are scored on a set none
   of whose tags were seen while tuning.

The answer sheets were drafted by Claude helpers and then spot-checked by a person (20 tags at
random, no field disagreed). Since the reader is also Claude, shared blind spots are possible.
That is the reason for the human spot check, and for keeping the stricter, harder set.

## First test: 191 hard tags

The draw over-represents tags a person had once corrected, so it is harder than ordinary
receiving.

| Reader | Fields right when on the tag | Invented when absent | Every field right | Cost a tag |
|---|---|---|---|---|
| Claude Opus 5.5 | 94.5% | 5.9% | 75.9% of tags | $0.032 |
| Claude Haiku 5.5 | 88.0% | 21.8% | 48.7% of tags | $0.001 |
| The dock's previous AI reader | 69.7% | 25.5% | 5.2% of tags | n/a |

**What was behind Opus's misses:**
- Washington area codes read as digits ("11133" for TI133), about 10 tags.
- Dealer conventions rather than misreads.
- Day-of-year dates left blank.
- A handful of real misreads, most of them flagged as hard to read.

The instructions were rewritten to explain how tags are laid out.

## Second test: 182 fresh tags, new instructions

| Reader | Fields right when on the tag | Invented when absent | Every field right | Seconds | Cents a tag (cached) |
|---|---|---|---|---|---|
| Opus 5.5, medium effort | 97.7% | 0.0% | 90.1% of tags | 8.2 | 2.1 |
| Opus 5.5, low effort | 96.9% | 1.4% | 87.9% of tags | 4.8 | 1.3 |
| The dock's previous AI reader | 66.3% | 29.7% | 8.8% of tags | n/a | n/a |

Opus at medium effort, per field:

| Field | Right |
|---|---|
| Harvest date | 99.5% |
| Final harvest date | 100% |
| Harvest area | 96.7% |
| Dealer certificate | 97.3% |
| Original shipper's certificate | 97.1% |
| Lot | 95.0% |

**Decision:** medium effort is the default. It never filled in a field that was not on the tag.
Low effort saves 0.8 cents a tag (about $12 a month at 1,500 tags) for a little more error.

The two sets differ in difficulty, so 94.5% against 97.7% does not by itself measure the new
instructions.

## Checks after the read

The rule checks in `tags/reader/checks.py` were scored on the hard set, using a tag's lot number
to confirm its harvest date (this held on 114 of 114 checked tags). They also limit review to
doubt about the fields a recall is traced by.

| | Before the checks | With the checks |
|---|---|---|
| Tags needing no human review | 33% | **87%** |
| Tags with every scored field right | 75.9% | 91.6% |
| Fields right | | 98.2% |
| Values invented | | 0.4% |
| Cost a tag | | 2.2 cents |

Of the tags filed without review, 4 of 159 differ from the answer sheet, and none of those is a
harvest date, area or certificate misread.

## From real use

`python manage.py score_confirmed` compares what the reader first said with what people confirmed
in the app. It flatters the reader if people confirm without looking, so the hand-checked test
remains the stricter number.
