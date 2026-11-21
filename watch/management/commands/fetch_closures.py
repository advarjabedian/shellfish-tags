"""Fetch every covered state's harvest-area status, record changes, and email the alerts.

    python manage.py fetch_closures            # all states, then alerts
    python manage.py fetch_closures --state FL --no-alerts

Meant to run on a schedule (every few hours). Safe to run as often as wanted.
"""

from django.core.management.base import BaseCommand

from watch import emails
from watch.sources import SOURCES
from watch.updates import update_state


class Command(BaseCommand):
    help = "Fetch shellfish harvest-area status for every covered state and send change alerts."

    def add_arguments(self, parser):
        parser.add_argument("--state", action="append", choices=list(SOURCES), help="Only this state (repeatable).")
        parser.add_argument("--no-alerts", action="store_true")

    def handle(self, *args, **opts):
        failed = 0
        for state in opts["state"] or list(SOURCES):
            run = update_state(state)
            if run.ok:
                self.stdout.write(f"{state}: {run.areas} areas, {run.closed} closed, {run.changes} change(s)")
            else:
                failed += 1
                self.stdout.write(self.style.WARNING(f"{state}: failed: {run.error[:300]}"))
        if not opts["no_alerts"]:
            self.stdout.write(f"Alerts sent: {emails.send_alerts()}")
        if failed:
            self.stderr.write(f"{failed} state(s) failed to fetch.")
