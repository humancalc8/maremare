import json
import secrets
import tempfile
from pathlib import Path

from django.core.management.base import CommandError
from django.test import TestCase

from core import receipt_agent
from core.models import ReceiptAgentDevice, ReceiptSettings
from tills.models import CashierShift

from .management.commands.print_receipts import Command
from .models import ReceiptPrintJob, Sale
from . import services
from .tests_screen import ScreenCase, post


class ReceiptAgentApiTests(ScreenCase):
    def setUp(self):
        super().setUp()
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        response = post(self.c, "/api/sales/checkout/cash/", {"tendered": "4000"}).json()
        self.sale = Sale.objects.get(pk=response["sale_id"])
        self.token = secrets.token_urlsafe(32)
        settings = ReceiptSettings.load()
        settings.printer_agent_token_hash = receipt_agent.token_hash(self.token)
        settings.save(update_fields=["printer_agent_token_hash"])

    def create_job(self, target, sale=None):
        return ReceiptPrintJob.objects.create(
            sale=sale or self.sale,
            requested_by=self.cashier,
            kind=ReceiptPrintJob.ORIGINAL,
            target=target,
            payload={"lines": ["Receipt"], "paper_mm": 80},
        )

    def agent_post(self, url, payload, **extra):
        return self.c.post(
            url,
            data=json.dumps(payload),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Bearer {self.token}",
            **extra,
        )

    def test_receipt_requests_route_to_local_agent_when_agent_is_enabled(self):
        response = self.c.get(f"/api/sales/receipt/{self.sale.pk}/").json()
        job = ReceiptPrintJob.objects.get(pk=response["print_job_id"])
        self.assertEqual(job.target, ReceiptPrintJob.LOCAL_AGENT)

    def test_sell_page_uses_the_assigned_till_scanner_mode(self):
        device = ReceiptAgentDevice.objects.create(
            name="Till 1",
            token_hash=receipt_agent.token_hash(secrets.token_urlsafe(32)),
            scanner_mode=ReceiptAgentDevice.SCANNER_USB_ONLY,
        )
        device.tills.add(self.till1)

        page = self.c.get("/pos/sell/")

        self.assertContains(page, 'data-scanner-mode="USB_ONLY"')

    def test_agent_claims_only_its_jobs_and_can_report_success(self):
        self.create_job(ReceiptPrintJob.SERVER)
        agent_job = self.create_job(ReceiptPrintJob.LOCAL_AGENT)

        response = self.agent_post("/api/receipt-agent/claim/", {}).json()

        self.assertEqual(response["job"]["id"], agent_job.pk)
        agent_job.refresh_from_db()
        self.assertEqual((agent_job.status, agent_job.attempts), (ReceiptPrintJob.PRINTING, 1))

        finished = self.agent_post(f"/api/receipt-agent/jobs/{agent_job.pk}/finish/", {})
        self.assertEqual(finished.status_code, 200)
        agent_job.refresh_from_db()
        self.assertEqual(agent_job.status, ReceiptPrintJob.PRINTED)
        self.assertIsNotNone(agent_job.printed_at)

    def test_agent_claims_and_finishes_a_drawer_job_without_a_sale(self):
        drawer_job = ReceiptPrintJob.objects.create(
            sale=None,
            till=self.till1,
            requested_by=self.cashier,
            kind=ReceiptPrintJob.DRAWER,
            target=ReceiptPrintJob.LOCAL_AGENT,
            payload={},
        )

        response = self.agent_post("/api/receipt-agent/claim/", {}).json()

        self.assertEqual(response["job"]["id"], drawer_job.pk)
        self.assertEqual(response["job"]["kind"], ReceiptPrintJob.DRAWER)
        self.assertEqual(response["job"]["payload"], {})
        finished = self.agent_post(f"/api/receipt-agent/jobs/{drawer_job.pk}/finish/", {})
        self.assertEqual(finished.status_code, 200)
        drawer_job.refresh_from_db()
        self.assertEqual(drawer_job.status, ReceiptPrintJob.PRINTED)

    def test_agent_authentication_requires_https_and_a_valid_token(self):
        url = "/api/receipt-agent/claim/"
        self.assertEqual(self.c.post(url, data="{}", content_type="application/json").status_code, 400)
        self.assertEqual(
            self.c.post(url, data="{}", content_type="application/json", secure=True,
                        HTTP_AUTHORIZATION="Bearer wrong-token").status_code,
            401,
        )

    def test_registered_agents_only_claim_and_finish_jobs_for_their_till(self):
        other_shift = CashierShift.objects.create(
            till=self.till2,
            cashier=self.cashier,
            authorized_by=self.supervisor,
            opening_float=0,
        )
        other_sale, _ = services.add_item(self.cashier, other_shift, code="6001111111111")
        other_job = self.create_job(ReceiptPrintJob.LOCAL_AGENT, sale=other_sale)
        other_drawer_job = ReceiptPrintJob.objects.create(
            sale=None,
            till=self.till2,
            requested_by=self.cashier,
            kind=ReceiptPrintJob.DRAWER,
            target=ReceiptPrintJob.LOCAL_AGENT,
            payload={},
        )

        device_token = secrets.token_urlsafe(32)
        device = ReceiptAgentDevice.objects.create(
            name="Till 1",
            token_hash=receipt_agent.token_hash(device_token),
            available_printers=["Receipt printer"],
            printer_name="Receipt printer",
        )
        device.tills.add(self.till1)
        device_request = lambda url: self.c.post(
            url,
            data=json.dumps({"printers": ["Receipt printer"]}),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Bearer {device_token}",
        )

        response = device_request("/api/receipt-agent/claim/").json()
        self.assertIsNone(response["job"])
        other_job.refresh_from_db()
        self.assertEqual(other_job.status, ReceiptPrintJob.QUEUED)
        other_drawer_job.refresh_from_db()
        self.assertEqual(other_drawer_job.status, ReceiptPrintJob.QUEUED)

        own_job = self.create_job(ReceiptPrintJob.LOCAL_AGENT)
        response = device_request("/api/receipt-agent/claim/").json()
        self.assertEqual(response["job"]["id"], own_job.pk)
        self.assertEqual(response["job"]["printer_name"], "Receipt printer")

        other_token = secrets.token_urlsafe(32)
        other_device = ReceiptAgentDevice.objects.create(
            name="Till 2",
            token_hash=receipt_agent.token_hash(other_token),
            available_printers=["Receipt printer"],
            printer_name="Receipt printer",
        )
        other_device.tills.add(self.till2)
        wrong_device_finish = self.c.post(
            f"/api/receipt-agent/jobs/{own_job.pk}/finish/",
            data=json.dumps({}),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Bearer {other_token}",
        )
        self.assertEqual(wrong_device_finish.status_code, 409)
        own_job.refresh_from_db()
        self.assertEqual(own_job.status, ReceiptPrintJob.PRINTING)

        self.assertEqual(device_request(f"/api/receipt-agent/jobs/{own_job.pk}/finish/").status_code, 200)

        own_drawer_job = ReceiptPrintJob.objects.create(
            sale=None,
            till=self.till1,
            requested_by=self.cashier,
            kind=ReceiptPrintJob.DRAWER,
            target=ReceiptPrintJob.LOCAL_AGENT,
            payload={},
        )
        response = device_request("/api/receipt-agent/claim/").json()
        self.assertEqual(response["job"]["id"], own_drawer_job.pk)
        wrong_device_finish = self.c.post(
            f"/api/receipt-agent/jobs/{own_drawer_job.pk}/finish/",
            data=json.dumps({}),
            content_type="application/json",
            secure=True,
            HTTP_AUTHORIZATION=f"Bearer {other_token}",
        )
        self.assertEqual(wrong_device_finish.status_code, 409)
        own_drawer_job.refresh_from_db()
        self.assertEqual(own_drawer_job.status, ReceiptPrintJob.PRINTING)
        self.assertEqual(device_request(f"/api/receipt-agent/jobs/{own_drawer_job.pk}/finish/").status_code, 200)

    def test_one_agent_can_claim_and_finish_jobs_for_multiple_tills(self):
        other_shift = CashierShift.objects.create(
            till=self.till2,
            cashier=self.cashier,
            authorized_by=self.supervisor,
            opening_float=0,
        )
        other_sale, _ = services.add_item(self.cashier, other_shift, code="6001111111111")
        till1_job = self.create_job(ReceiptPrintJob.LOCAL_AGENT)
        till2_job = self.create_job(ReceiptPrintJob.LOCAL_AGENT, sale=other_sale)
        device_token = secrets.token_urlsafe(32)
        device = ReceiptAgentDevice.objects.create(
            name="Shared printer host",
            token_hash=receipt_agent.token_hash(device_token),
            available_printers=["Receipt printer"],
            printer_name="Receipt printer",
        )
        device.tills.add(self.till1, self.till2)

        def device_post(url):
            return self.c.post(
                url,
                data=json.dumps({"printers": ["Receipt printer"]}),
                content_type="application/json",
                secure=True,
                HTTP_AUTHORIZATION=f"Bearer {device_token}",
            )

        first = device_post("/api/receipt-agent/claim/").json()["job"]
        self.assertEqual(first["id"], till1_job.pk)
        self.assertEqual(device_post(f"/api/receipt-agent/jobs/{first['id']}/finish/").status_code, 200)

        second = device_post("/api/receipt-agent/claim/").json()["job"]
        self.assertEqual(second["id"], till2_job.pk)
        self.assertEqual(device_post(f"/api/receipt-agent/jobs/{second['id']}/finish/").status_code, 200)


class ReceiptAgentConfigTests(TestCase):
    def test_remote_agent_config_requires_https_and_printer(self):
        with tempfile.TemporaryDirectory() as folder:
            config_path = Path(folder) / "agent.json"
            config_path.write_text(json.dumps({
                "server_url": "http://pos.example.com",
                "token": secrets.token_urlsafe(32),
                "printer_name": "Receipt printer",
            }), encoding="utf-8")
            with self.assertRaisesMessage(CommandError, "https://"):
                Command.read_remote_config(config_path)
