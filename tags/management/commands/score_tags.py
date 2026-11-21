"""Score saved readings against a hand-checked truth file.

    python manage.py score_tags --truth data/eval/truth.csv --results data/eval/results.csv

Makes no API calls. Prints accuracy per model and per field, and writes every disagreement to a
CSV so the misreads can be looked at one by one.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from tags import evalkit


class Command(BaseCommand):
    help = "Compare read_tags results with a truth file and report accuracy per field."

    def add_arguments(self, parser):
        parser.add_argument("--truth", default="data/eval/truth.csv")
        parser.add_argument("--results", default="data/eval/results.csv")
        parser.add_argument("--mismatches", default="data/eval/mismatches.csv")

    def handle(self, *args, **opts):
        for name in ("truth", "results"):
            if not Path(opts[name]).exists():
                raise CommandError(f"{opts[name]} does not exist.")
        truth_rows = evalkit.read_csv(opts["truth"])
        columns = set(truth_rows[0]) if truth_rows else set()
        # An answer sheet from the review page marks each tag; only checked ones are truth.
        if "status" in columns:
            truth_rows = [r for r in truth_rows if r.get("status") == "checked"]
        truth = {row["file"]: row for row in truth_rows}
        fields = [k for k in evalkit.FIELD_KEYS if k in columns]
        results = evalkit.read_csv(opts["results"])
        # Readings from different models, instruction versions or effort levels are scored apart.
        # A later row for the same photo and label replaces an earlier one (a retried read).
        def label(row):
            extra = [f"prompt {row['prompt']}"] if row.get("prompt") else []
            extra += [f"effort {row['effort']}"] if row.get("effort") else []
            return row["model"] + (f" [{', '.join(extra)}]" if extra else "")

        latest = {(row["file"], label(row)): row for row in results}
        pairs = [(model, truth[file], row) for (file, model), row in latest.items() if file in truth]
        unscored = sorted({file for file, _ in latest} - set(truth))
        if not pairs:
            raise CommandError("No photo appears in both files. Check the 'file' column in each.")

        scores, mismatches = evalkit.score(pairs, fields)
        self.stdout.write(f"Scoring {len(truth)} checked tag(s) on {len(fields)} field(s).\n")
        self.stdout.write(evalkit.report(scores))
        if unscored:
            self.stdout.write(self.style.WARNING(
                f"{len(unscored)} photo(s) have readings but no truth row and were not scored."))
        evalkit.write_csv(
            opts["mismatches"],
            ["file", "model", "field", "problem", "truth", "reader", "reader_flagged_uncertain"],
            mismatches,
        )
        self.stdout.write(f"{len(mismatches)} disagreement(s) written to {opts['mismatches']}.")
