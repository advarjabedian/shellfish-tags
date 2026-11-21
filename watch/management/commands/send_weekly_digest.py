from django.core.management.base import BaseCommand

from watch import emails


class Command(BaseCommand):
    help = "Email every confirmed subscriber this week's closure summary."

    def handle(self, *args, **opts):
        self.stdout.write(f"Digests sent: {emails.send_digest()}")
