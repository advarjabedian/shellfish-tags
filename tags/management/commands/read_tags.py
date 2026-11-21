"""Run the reader over a folder of tag photos and save what it read.

    python manage.py read_tags data/tag_photos
    python manage.py read_tags data/tag_photos --models claude-opus-5-5,claude-haiku-5-5
    python manage.py read_tags data/tag_photos --truth-template data/eval/truth.csv

Every read is a paid API call, so the command says how many it is about to make and waits for a
yes (or pass --yes). Results are appended as each photo finishes; a re-run skips photos already
read by that model, so an interrupted run loses nothing.
"""

import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tags import evalkit
from tags.reader import ReaderError, read_tag
from tags.reader.claude import PROMPT_VERSION

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}


class Command(BaseCommand):
    help = "Read every tag photo in a folder with one or more models and save the results as CSV."

    def add_arguments(self, parser):
        parser.add_argument("folder", help="Folder of tag photos (searched recursively).")
        parser.add_argument("--models", default=settings.TAG_READER_MODEL,
                            help="Comma-separated model IDs to compare.")
        parser.add_argument("--effort", default=settings.TAG_READER_EFFORT)
        parser.add_argument("--out", default="data/eval/results.csv")
        parser.add_argument("--limit", type=int, help="Read at most this many photos.")
        parser.add_argument("--redo", action="store_true", help="Read again even if already in --out.")
        parser.add_argument("--truth-template",
                            help="Also write a draft truth file from the first model's readings, "
                                 "for a person to correct against the photos.")
        parser.add_argument("--yes", action="store_true", help="Do not ask before spending.")

    def handle(self, *args, **opts):
        folder = Path(opts["folder"])
        if not folder.is_dir():
            raise CommandError(f"{folder} is not a folder.")
        photos = sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES)
        if opts["limit"]:
            photos = photos[: opts["limit"]]
        if not photos:
            raise CommandError(f"No photos found in {folder}.")
        models = [m.strip() for m in opts["models"].split(",") if m.strip()]
        out = Path(opts["out"])
        out.parent.mkdir(parents=True, exist_ok=True)

        done = set()
        if out.exists() and not opts["redo"]:
            # A reading made with older instructions does not count as done.
            done = {(r["file"], r["model"]) for r in evalkit.read_csv(out)
                    if not r.get("error") and r.get("prompt") == PROMPT_VERSION}
        todo = [(p, m) for m in models for p in photos if (p.relative_to(folder).as_posix(), m) not in done]

        self.stdout.write(f"{len(photos)} photos, {len(models)} model(s): {len(todo)} reads to make "
                          f"({len(photos) * len(models) - len(todo)} already in {out}).")
        if todo and not opts["yes"]:
            self.stdout.write("Each read is a paid API call (roughly a fraction of a cent to a few cents).")
            if input("Go ahead? [y/N] ").strip().lower() not in ("y", "yes"):
                self.stdout.write("Nothing was read.")
                return

        new_file = not out.exists() or opts["redo"]
        if not new_file:
            with open(out, encoding="utf-8") as handle:
                header = handle.readline().strip().split(",")
            if header != evalkit.RESULT_COLUMNS:
                raise CommandError(f"{out} was written by an older version (different columns). "
                                   "Use a new --out file, or --redo to start it again.")
        with open(out, "w" if new_file else "a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=evalkit.RESULT_COLUMNS, extrasaction="ignore")
            if new_file:
                writer.writeheader()
            for index, (photo, model) in enumerate(todo, 1):
                name = photo.relative_to(folder).as_posix()
                row = {"file": name, "model": model, "prompt": PROMPT_VERSION, "effort": opts["effort"]}
                try:
                    reading = read_tag(photo.read_bytes(), model=model, effort=opts["effort"])
                except ReaderError as exc:
                    row["error"] = str(exc)
                    self.stdout.write(self.style.WARNING(f"[{index}/{len(todo)}] {name} ({model}): {exc}"))
                else:
                    row.update(reading.fields)
                    row.update(
                        tag_type=reading.tag_type, uncertain=";".join(reading.uncertain),
                        input_tokens=reading.input_tokens, output_tokens=reading.output_tokens,
                        cache_read_tokens=reading.cache_read_tokens,
                        cache_write_tokens=reading.cache_write_tokens,
                        seconds=reading.seconds,
                    )
                    self.stdout.write(f"[{index}/{len(todo)}] {name} ({model}): {reading.seconds:.1f}s")
                writer.writerow(row)
                handle.flush()

        self.stdout.write(self.style.SUCCESS(f"Results are in {out}."))
        if opts["truth_template"]:
            self._truth_template(Path(opts["truth_template"]), out, models[0])

    def _truth_template(self, path, results, model):
        if path.exists():
            self.stdout.write(self.style.WARNING(
                f"{path} already exists and was left alone, so corrections are not overwritten."))
            return
        rows = [r for r in evalkit.read_csv(results) if r["model"] == model and not r.get("error")]
        path.parent.mkdir(parents=True, exist_ok=True)
        evalkit.write_csv(path, evalkit.TRUTH_COLUMNS, rows)
        self.stdout.write(
            f"Draft truth file written to {path} from {model}'s readings ({len(rows)} tags).\n"
            "Open it beside the photos and correct every cell to what the tag really says, leaving a\n"
            "cell empty when the tag does not carry that field. Until it is corrected it only\n"
            "measures the reader against itself."
        )
