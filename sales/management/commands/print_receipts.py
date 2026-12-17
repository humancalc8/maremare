import json
import logging
from logging.handlers import RotatingFileHandler
import time
from pathlib import Path
from urllib.parse import urlparse

from django.core.management.base import BaseCommand, CommandError

from sales import printing
from sales.models import ReceiptPrintJob
from sales.receipt_agent_client import ReceiptAgentError, claim, finish


class Command(BaseCommand):
    help = "Process queued receipts and cash drawer commands on the Windows printer or remote agent."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true", help="Keep checking for new receipts.")
        parser.add_argument("--interval", type=float, default=2, help="Seconds between checks when looping.")
        parser.add_argument("--remote-config", help="JSON configuration for a VPS-connected local printer agent.")

    def handle(self, *args, **options):
        if options["interval"] <= 0:
            raise CommandError("--interval must be greater than zero.")
        if options["remote_config"]:
            self.handle_remote(options["remote_config"], options["loop"], options["interval"])
            return

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(["WinesPOS receipt printer"])
        while True:
            job_id = printing.claim_receipt_print_job()
            if job_id is None:
                if not options["loop"]:
                    return
                time.sleep(options["interval"])
                continue

            printer_name = printing.configured_printer()
            job = ReceiptPrintJob.objects.get(pk=job_id)
            try:
                if not printer_name:
                    raise ValueError("No receipt printer is configured in Receipt settings.")
                printing.print_job(job.kind, job.payload, printer_name)
            except (OSError, RuntimeError, ValueError) as exc:
                message = str(exc) or exc.__class__.__name__
                printing.finish_receipt_print_job(job_id, error=message)
                self.stderr.write(self.style.ERROR(f"Printer job {job_id} failed: {message}"))
            else:
                printing.finish_receipt_print_job(job_id)
                self.stdout.write(self.style.SUCCESS(f"Printer job {job_id} completed on '{printer_name}'."))

            if not options["loop"]:
                return

    def handle_remote(self, config_path, loop, interval):
        config = self.read_remote_config(config_path)
        logger = logging.getLogger(f"winespos.receipt-agent.{id(self)}")
        logger.setLevel(logging.INFO)
        handler = RotatingFileHandler(
            Path(config_path).with_name("receipt-printer-agent.log"),
            maxBytes=2 * 1024 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        from PySide6.QtPrintSupport import QPrinterInfo
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(["WinesPOS local receipt agent"])
        logger.info("Receipt agent started for %s", config["server_url"])
        while True:
            try:
                job = claim(config["server_url"], config["token"], QPrinterInfo.availablePrinterNames())
            except ReceiptAgentError as exc:
                logger.error("%s", exc)
                self.stderr.write(self.style.ERROR(str(exc)))
                if not loop:
                    raise CommandError(str(exc)) from exc
                time.sleep(interval)
                continue

            if job is None:
                if not loop:
                    return
                time.sleep(interval)
                continue

            error = ""
            printer_name = job.get("printer_name") or config["printer_name"]
            try:
                printing.print_job(job.get("kind"), job["payload"], printer_name)
            except (OSError, RuntimeError, ValueError) as exc:
                error = str(exc) or exc.__class__.__name__
            try:
                finish(config["server_url"], config["token"], job["id"], error)
            except ReceiptAgentError as exc:
                message = f"Printer job {job['id']} result was not saved; check the printer before retrying: {exc}"
                logger.error("%s", message)
                self.stderr.write(self.style.ERROR(message))
            else:
                if error:
                    logger.error("Printer job %s failed: %s", job["id"], error)
                    self.stderr.write(self.style.ERROR(f"Printer job {job['id']} failed: {error}"))
                else:
                    logger.info("Printer job %s completed on '%s'.", job["id"], printer_name)
                    self.stdout.write(self.style.SUCCESS(
                        f"Printer job {job['id']} completed on '{printer_name}'."))

            if not loop:
                handler.close()
                logger.removeHandler(handler)
                return

    @staticmethod
    def read_remote_config(config_path):
        try:
            with Path(config_path).open(encoding="utf-8-sig") as file:
                config = json.load(file)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CommandError(f"Cannot read printer-agent configuration: {exc}") from exc
        if not isinstance(config, dict):
            raise CommandError("Printer-agent configuration must be a JSON object.")

        server_url = config.get("server_url")
        token = config.get("token")
        printer_name = config.get("printer_name")
        device_id = config.get("device_id")
        parsed_url = urlparse(server_url) if isinstance(server_url, str) else None
        if (parsed_url is None or parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username
                or parsed_url.password or parsed_url.query or parsed_url.fragment):
            raise CommandError("Printer-agent server_url must be a valid https:// address without credentials or query.")
        if not isinstance(token, str) or len(token) < 32 or token != token.strip():
            raise CommandError("Printer-agent token is missing or invalid.")
        if not isinstance(printer_name, str):
            raise CommandError("Printer-agent printer_name must be text.")
        if not printer_name.strip() and not isinstance(device_id, int):
            raise CommandError("Printer-agent printer_name is required.")
        if isinstance(device_id, bool) or (device_id is not None and (not isinstance(device_id, int) or device_id < 1)):
            raise CommandError("Printer-agent device_id is invalid.")
        return {
            "server_url": server_url.rstrip("/"),
            "token": token,
            "printer_name": printer_name.strip(),
            "device_id": device_id,
        }
