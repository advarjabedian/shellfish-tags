"""The accuracy test: how often does the reader get each field right on real tags?

Two sources of truth feed the same scoring:

- a hand-checked spreadsheet of tag photos (`manage.py read_tags` then `manage.py score_tags`), and
- tags confirmed in the app, where a person's corrections are compared with what the reader
  first said (`manage.py score_confirmed`).

Two numbers are reported per field, because they fail differently in a receiving record:

- right when present: of the tags that carry the field, how many the reader got exactly right;
- invented when absent: of the tags that do not carry it, how many the reader filled in anyway.
"""

import csv
from collections import defaultdict
from dataclasses import dataclass, field

from .reader.fields import BY_KEY, FIELD_KEYS
from .reader.normalize import comparable, same

# US dollars per million tokens (input, output), Anthropic list prices as of 2026-11-03.
# Only used to estimate what a test run costs; check current prices before quoting them.
PRICES = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

RESULT_COLUMNS = ["file", "model", "prompt", "effort", "error", "tag_type", *FIELD_KEYS, "uncertain",
                  "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "seconds"]
TRUTH_COLUMNS = ["file", "tag_type", *FIELD_KEYS]


def cost(model, input_tokens, output_tokens, cache_read=0, cache_write=0):
    """Dollars for one read, or None when the model's price is not in the table."""
    price = PRICES.get(model)
    if not price:
        return None
    # Cache writes (5-minute) cost 1.25x input; cache reads 0.05x on Opus/Sonnet 5.5, 0.1x elsewhere.
    read_rate = 0.05 if model in ("claude-opus-5-5", "claude-sonnet-5-5") else 0.1
    return (input_tokens * price[0] + cache_write * price[0] * 1.25 + cache_read * price[0] * read_rate
            + output_tokens * price[1]) / 1_000_000


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, columns, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


@dataclass
class FieldScore:
    present: int = 0          # tags where the truth has a value
    right: int = 0            # ...and the reader matched it
    blank_when_present: int = 0   # ...and the reader returned nothing
    absent: int = 0           # tags where the truth is blank
    invented: int = 0         # ...and the reader filled something in
    wrong_flagged: int = 0    # wrong or invented, and the reader had marked the field uncertain

    @property
    def wrong(self):
        return self.present - self.right

    @property
    def accuracy(self):
        return self.right / self.present if self.present else None

    @property
    def invented_rate(self):
        return self.invented / self.absent if self.absent else None


@dataclass
class ModelScore:
    tags: int = 0
    errors: int = 0
    tag_type_right: int = 0
    all_fields_right: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    seconds: float = 0.0
    fields: dict = field(default_factory=dict)

    def total(self):
        out = FieldScore()
        for score in self.fields.values():
            for name in ("present", "right", "blank_when_present", "absent", "invented", "wrong_flagged"):
                setattr(out, name, getattr(out, name) + getattr(score, name))
        return out


def score(pairs, fields=FIELD_KEYS):
    """Score readings against truth.

    `pairs` yields (model, truth, reading) where truth and reading are dicts keyed by field
    (reading may also carry 'error', 'tag_type', 'uncertain', token counts and seconds).
    Only `fields` are scored: an answer sheet that does not cover a field says nothing about it.
    Returns ({model: ModelScore}, [mismatch rows]).
    """
    fields = [k for k in FIELD_KEYS if k in set(fields)]
    scores, mismatches = defaultdict(lambda: ModelScore(fields={k: FieldScore() for k in fields})), []
    for model, truth, reading in pairs:
        ms = scores[model]
        ms.tags += 1
        ms.input_tokens += int(reading.get("input_tokens") or 0)
        ms.output_tokens += int(reading.get("output_tokens") or 0)
        ms.cache_read_tokens += int(reading.get("cache_read_tokens") or 0)
        ms.cache_write_tokens += int(reading.get("cache_write_tokens") or 0)
        ms.seconds += float(reading.get("seconds") or 0)
        if reading.get("error"):
            ms.errors += 1
        if truth.get("tag_type") and truth.get("tag_type") == reading.get("tag_type"):
            ms.tag_type_right += 1
        uncertain = reading.get("uncertain") or []
        if isinstance(uncertain, str):
            uncertain = [u for u in uncertain.split(";") if u]
        all_right = True
        for key in fields:
            want, got = str(truth.get(key) or "").strip(), str(reading.get(key) or "").strip()
            fs = ms.fields[key]
            problem = None
            if want:
                fs.present += 1
                if same(key, want, got):
                    fs.right += 1
                elif not got:
                    fs.blank_when_present += 1
                    problem = "left blank"
                else:
                    problem = "wrong"
            else:
                fs.absent += 1
                if comparable(key, got):
                    fs.invented += 1
                    problem = "invented"
            if problem:
                all_right = False
                flagged = key in uncertain
                if flagged and problem != "left blank":
                    fs.wrong_flagged += 1
                mismatches.append({
                    "file": truth.get("file", ""), "model": model, "field": BY_KEY[key].label,
                    "problem": problem, "truth": want, "reader": got,
                    "reader_flagged_uncertain": "yes" if flagged else "",
                })
        if all_right and not reading.get("error"):
            ms.all_fields_right += 1
    return dict(scores), mismatches


def _pct(value):
    return "  n/a" if value is None else f"{value * 100:5.1f}%"


def report(scores):
    """A plain-text report of score() output, one block per model."""
    lines = []
    for model, ms in sorted(scores.items()):
        total = ms.total()
        lines.append(f"Model: {model}")
        lines.append(f"  Tags scored: {ms.tags}   reads that failed: {ms.errors}")
        lines.append(f"  Tags with every field right: {ms.all_fields_right} of {ms.tags} "
                     f"({_pct(ms.all_fields_right / ms.tags if ms.tags else None).strip()})")
        lines.append(f"  Fields right when present on the tag: {total.right} of {total.present} "
                     f"({_pct(total.accuracy).strip()})")
        lines.append(f"  Fields invented when absent from the tag: {total.invented} of {total.absent} "
                     f"({_pct(total.invented_rate).strip()})")
        wrong_filled = (total.wrong - total.blank_when_present) + total.invented
        if wrong_filled:
            lines.append(f"  Of the {wrong_filled} wrong or invented values, the reader had flagged "
                         f"{total.wrong_flagged} as hard to read.")
        # A label such as "claude-opus-5-5 [prompt 2026-11-22.2]" is priced as its model.
        dollars = cost(model.split(" [")[0], ms.input_tokens, ms.output_tokens,
                       ms.cache_read_tokens, ms.cache_write_tokens)
        tokens = ms.input_tokens + ms.output_tokens + ms.cache_read_tokens + ms.cache_write_tokens
        if ms.tags and tokens:
            per_tag = f"${dollars / ms.tags:.4f} a tag" if dollars is not None else "price not in table"
            lines.append(f"  Average {ms.seconds / ms.tags:.1f}s and "
                         f"{tokens // ms.tags} tokens a tag ({per_tag}).")
        lines.append("")
        lines.append(f"  {'Field':<38}{'on tag':>7}{'right':>7}{'accuracy':>10}{'blank':>7}"
                     f"{'absent':>8}{'invented':>10}")
        for key, fs in ms.fields.items():
            lines.append(f"  {BY_KEY[key].label:<38}{fs.present:>7}{fs.right:>7}{_pct(fs.accuracy):>10}"
                         f"{fs.blank_when_present:>7}{fs.absent:>8}{fs.invented:>10}")
        lines.append("")
    return "\n".join(lines)
