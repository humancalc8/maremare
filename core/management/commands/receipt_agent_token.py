import secrets

from django.core.management.base import BaseCommand

from core import receipt_agent
from core.models import ReceiptSettings
from sales.models import ReceiptPrintJob


class Command(BaseCommand):
    help = "Issue or revoke the one-time token for the VPS receipt printer agent."

    def add_arguments(self, parser):
        parser.add_argument("--revoke", action="store_true", help="Disable the receipt printer agent.")

    def handle(self, *args, **options):
        settings = ReceiptSettings.load()
        if options["revoke"]:
            settings.printer_agent_token_hash = ""
            settings.save(update_fields=["printer_agent_token_hash"])
            self.stdout.write(self.style.WARNING("Receipt printer agent disabled."))
            return

        token = secrets.token_urlsafe(32)
        settings.printer_agent_token_hash = receipt_agent.token_hash(token)
        settings.save(update_fields=["printer_agent_token_hash"])
        ReceiptPrintJob.objects.filter(
            status__in=[ReceiptPrintJob.QUEUED, ReceiptPrintJob.PRINTING],
        ).update(target=ReceiptPrintJob.LOCAL_AGENT)
        self.stdout.write(self.style.SUCCESS("Copy this token into the printer-host installation now; it will not be shown again:"))
        self.stdout.write(token)
