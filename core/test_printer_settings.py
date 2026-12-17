from unittest.mock import patch

from accounts.tests import BaseCase
from core.models import AuditLog, ReceiptSettings


class LocalPrinterSettingsTests(BaseCase):
    def test_detected_printer_can_be_selected_and_saved(self):
        self.client.force_login(self.manager)
        with patch("core.views._available_local_printers", return_value=(["XP-Q80B"], "")):
            response = self.client.get("/app/settings/printer/")

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, '<select id="printer-name" name="printer_name">')
            self.assertContains(response, '<option value="XP-Q80B">XP-Q80B</option>')

            response = self.client.post("/app/settings/printer/", {"printer_name": "XP-Q80B"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Printer settings saved.")
        self.assertEqual(ReceiptSettings.load().printer_name, "XP-Q80B")
        self.assertEqual(self.client.get("/api/receipt/printer/").json()["printer_name"], "XP-Q80B")
        self.assertTrue(AuditLog.objects.filter(action="settings.receipt_printer_changed").exists())

    def test_rejects_a_printer_that_is_not_installed(self):
        self.client.force_login(self.manager)
        with patch("core.views._available_local_printers", return_value=(["XP-Q80B"], "")):
            response = self.client.post("/app/settings/printer/", {"printer_name": "not-installed"})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Choose one of the printers detected on this computer.")
        self.assertEqual(ReceiptSettings.load().printer_name, "")

    def test_printer_settings_require_manager_permission(self):
        self.client.force_login(self.cashier)

        response = self.client.get("/app/settings/printer/")

        self.assertEqual(response.status_code, 403)
