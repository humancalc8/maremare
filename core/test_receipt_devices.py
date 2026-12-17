import json
import secrets
from datetime import timedelta

from django.utils import timezone

from accounts.tests import BaseCase
from tills.models import Till

from . import receipt_agent
from .models import AuditLog, ReceiptAgentDevice, ReceiptAgentPairingCode


class ReceiptAgentPairingTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.payload = {
            "pairing_code": "ABCDEFGH2345",
            "name": "Till computer",
            "printer_name": "Receipt printer",
            "printer_type": ReceiptAgentDevice.PRINTER_RECEIPT,
            "scanner_mode": ReceiptAgentDevice.SCANNER_USB_ONLY,
            "printers": ["Receipt printer"],
        }

    def create_pairing_code(self, *, expires_at=None):
        return ReceiptAgentPairingCode.objects.create(
            code_hash=receipt_agent.pairing_code_hash(self.payload["pairing_code"]),
            created_by=self.manager,
            expires_at=expires_at or timezone.now() + timedelta(minutes=30),
        )

    def pair(self, payload=None, *, secure=True):
        return self.client.post(
            "/api/receipt-agent/pair/",
            data=json.dumps(payload or self.payload),
            content_type="application/json",
            secure=secure,
        )

    def test_pairing_code_creates_device_and_can_only_be_used_once(self):
        pairing = self.create_pairing_code()

        response = self.pair()

        self.assertEqual(response.status_code, 200)
        body = response.json()
        device = ReceiptAgentDevice.objects.get(pk=body["device_id"])
        self.assertEqual(device.name, "Till computer")
        self.assertEqual(device.available_printers, ["Receipt printer"])
        self.assertEqual(device.scanner_mode, ReceiptAgentDevice.SCANNER_USB_ONLY)
        self.assertEqual(device.token_hash, receipt_agent.token_hash(body["token"]))
        self.assertNotEqual(device.token_hash, body["token"])
        pairing.refresh_from_db()
        self.assertIsNotNone(pairing.used_at)
        self.assertEqual(self.pair().status_code, 401)

    def test_pairing_requires_https_and_a_live_valid_code(self):
        self.create_pairing_code(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.pair(secure=False).status_code, 400)
        self.assertEqual(self.pair().status_code, 401)

    def test_pairing_rejects_a_printer_not_reported_by_the_till(self):
        self.create_pairing_code()
        payload = dict(self.payload, printer_name="Missing printer")

        response = self.pair(payload)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ReceiptAgentDevice.objects.exists())


class ReceiptAgentDeviceManagementTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def make_device(self, *, last_seen, active=True):
        return ReceiptAgentDevice.objects.create(
            name="Till computer",
            token_hash=receipt_agent.token_hash(secrets.token_urlsafe(32)),
            active=active,
            last_seen=last_seen,
        )

    def test_listing_shows_heartbeat_status_and_only_offline_removal_action(self):
        now = timezone.now()
        self.make_device(last_seen=now - timedelta(hours=1))
        self.make_device(last_seen=now)

        response = self.client.get("/manage/devices/")

        self.assertContains(response, "(offline)")
        self.assertContains(response, "(online)")
        self.assertEqual(response.content.decode().count("Remove offline printer host"), 1)

    def test_manager_can_remove_offline_device_and_removal_is_audited(self):
        device = self.make_device(last_seen=timezone.now() - timedelta(hours=1))

        response = self.client.post("/manage/devices/", {
            "action": "delete_device",
            "device_id": device.pk,
        })

        self.assertRedirects(response, "/manage/devices/")
        self.assertFalse(ReceiptAgentDevice.objects.filter(pk=device.pk).exists())
        audit_entry = AuditLog.objects.get(action="settings.receipt_device_removed")
        self.assertEqual(audit_entry.object_ref, str(device.pk))
        self.assertEqual(audit_entry.previous_value["device_name"], "Till computer")

    def test_recently_connected_device_cannot_be_removed_as_offline(self):
        device = self.make_device(last_seen=timezone.now())

        response = self.client.post("/manage/devices/", {
            "action": "delete_device",
            "device_id": device.pk,
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This till checked in recently.")
        self.assertTrue(ReceiptAgentDevice.objects.filter(pk=device.pk).exists())

    def test_one_printer_device_can_serve_multiple_tills_but_till_assignment_is_unique(self):
        till1, till2 = list(Till.objects.order_by("number")[:2])
        device = self.make_device(last_seen=timezone.now())
        device.available_printers = ["Receipt printer"]
        device.save(update_fields=["available_printers"])

        response = self.client.post("/manage/devices/", {
            "action": "save_device",
            "device_id": device.pk,
            "printer_type": ReceiptAgentDevice.PRINTER_RECEIPT,
            "printer_name": "Receipt printer",
            "scanner_mode": ReceiptAgentDevice.SCANNER_NONE,
            "tills": [str(till1.pk), str(till2.pk)],
        })

        self.assertRedirects(response, "/manage/devices/")
        self.assertSetEqual(set(device.tills.values_list("pk", flat=True)), {till1.pk, till2.pk})

        other_device = self.make_device(last_seen=timezone.now())
        other_device.available_printers = ["Receipt printer"]
        other_device.save(update_fields=["available_printers"])
        conflict = self.client.post("/manage/devices/", {
            "action": "save_device",
            "device_id": other_device.pk,
            "printer_type": ReceiptAgentDevice.PRINTER_RECEIPT,
            "printer_name": "Receipt printer",
            "scanner_mode": ReceiptAgentDevice.SCANNER_NONE,
            "tills": [str(till1.pk)],
        })

        self.assertEqual(conflict.status_code, 200)
        self.assertContains(conflict, "Each till can be assigned to only one printer agent.")
        self.assertFalse(other_device.tills.exists())

    def test_non_manager_cannot_remove_offline_device(self):
        device = self.make_device(last_seen=timezone.now() - timedelta(hours=1))
        self.client.force_login(self.cashier)

        response = self.client.post("/manage/devices/", {
            "action": "delete_device",
            "device_id": device.pk,
        })

        self.assertEqual(response.status_code, 403)
        self.assertTrue(ReceiptAgentDevice.objects.filter(pk=device.pk).exists())
