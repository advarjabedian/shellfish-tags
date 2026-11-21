"""Accuracy measured from real use: what the reader first said against what a person confirmed.

    python manage.py score_confirmed
    python manage.py score_confirmed --company 3 --since 2026-12-01

Makes no API calls. A confirmed tag whose fields nobody changed counts as all right, so this
flatters the reader if people confirm without looking; the hand-checked test (score_tags) is the
stricter number.
"""

from django.core.management.base import BaseCommand

from tags import evalkit
from tags.models import TagScan
from tags.reader.normalize import parse_date


class Command(BaseCommand):
    help = "Score the reader against the corrections people made when confirming tags."

    def add_arguments(self, parser):
        parser.add_argument("--company", type=int, help="Only this company's tags (its ID).")
        parser.add_argument("--since", help="Only tags confirmed on or after this date (YYYY-MM-DD).")

    def handle(self, *args, **opts):
        # Tags confirmed automatically were never checked by a person, so they prove nothing here.
        scans = TagScan.objects.filter(status=TagScan.CONFIRMED, auto_confirmed=False).exclude(ai_fields={})
        if opts["company"]:
            scans = scans.filter(company_id=opts["company"])
        since = parse_date(opts["since"])
        if since:
            scans = scans.filter(confirmed_at__date__gte=since)

        pairs = []
        for scan in scans.iterator():
            truth = {**scan.field_values(), "file": f"tag {scan.pk}", "tag_type": scan.tag_type}
            reading = {
                **scan.ai_fields, "tag_type": scan.ai_tag_type, "uncertain": scan.uncertain_fields,
                "input_tokens": scan.input_tokens, "output_tokens": scan.output_tokens,
                "seconds": scan.read_seconds,
            }
            pairs.append((scan.model_id or "unknown", truth, reading))
        if not pairs:
            self.stdout.write("No confirmed tags with a reading to compare yet.")
            return
        scores, _ = evalkit.score(pairs)
        self.stdout.write(evalkit.report(scores))
