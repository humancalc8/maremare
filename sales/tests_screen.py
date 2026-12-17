"""Phase 3, second half: the sales screen pages, the approval hand-shake the screen relies on, and receipts as the screen uses them."""
import json
import re
from decimal import Decimal as D
from unittest.mock import patch

from django.test import Client
from django.urls import resolve

from core.models import AuditLog, ReceiptAgentDevice, ShopSettings
from tills.models import CashierShift

from . import printing, rules
from .models import ReceiptPrintJob, Sale
from .tests import SalesCase

def post(client, url, payload=None):
    return client.post(url, data=json.dumps(payload or {}), content_type="application/json")


class ScreenCase(SalesCase):
    def setUp(self):
        super().setUp()
        self.c = Client()
        self.c.force_login(self.cashier)
        session = self.c.session
        session["pos_till"] = 1
        session.save()

    def other_client(self, user, till=1):
        client = Client()
        client.force_login(user)
        session = client.session
        session["pos_till"] = till
        session.save()
        return client


class SellPageTests(ScreenCase):
    def test_needs_login_cashier_permission_and_open_shift(self):
        self.assertEqual(Client().get("/pos/sell/").status_code, 302)
        clerk = self.other_client(self.clerk)
        self.assertEqual(clerk.get("/pos/sell/").status_code, 302)
        CashierShift.objects.filter(pk=self.shift.pk).update(closed_at=self.shift.opened_at)
        self.assertEqual(self.c.get("/pos/sell/").status_code, 302)

    def test_page_shows_who_is_selling_and_the_keyboard_guide(self):
        html = self.c.get("/pos/sell/").content.decode()
        config = self.c.get("/api/sales/config/").json()
        for text in ("Authorized by", 'id="scan"', "Pay",
                     "Supervisor authorization", "Shift summary"):
            self.assertIn(text, html)
        self.assertIn(".cartbox tbody tr:not(.sel):hover td{background:var(--btn)}", html)
        self.assertEqual((config["cashier"], config["authorized_by"]),
                         (self.cashier.display_name, self.supervisor.display_name))
        self.assertEqual(config["shortcuts"]["complete"], "F9")

    def test_pos_navigation_includes_workspace_links(self):
        cashier_page = self.c.get("/pos/sell/")
        self.assertContains(cashier_page, 'href="/app/manager/"')
        self.assertNotContains(cashier_page, 'href="/app/receiving/"')

        CashierShift.objects.create(
            till=self.till2, cashier=self.manager, authorized_by=self.supervisor, opening_float=D("0"))
        manager_page = self.other_client(self.manager, till=2).get("/pos/sell/")
        self.assertContains(manager_page, 'href="/app/receiving/"')

    def test_mobile_pay_uses_payment_method_selection_and_f8_explains_mpesa(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('data-act="payment"', html)
        self.assertIn("Choose cash or M-PESA payment", self.c.get("/api/sales/config/").json()["actions"]["payment"])
        self.assertEqual(self.c.get("/api/sales/config/").json()["shortcuts"]["payment"], "F8")

    def test_payment_and_more_dialogs_avoid_motion_and_intermediate_focus_jumps(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertNotIn("backdrop-filter:blur", html)
        self.assertNotIn("animation:pop", html)
        self.assertIn("function closeDialog(d, restoreFocus)", html)
        self.assertIn("closeDialog(d, false);", html)

    def test_mobile_search_and_cart_support_touch_without_keyboard(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('id="sr-close"', html)
        self.assertIn("Tap a product to add it.", html)
        self.assertIn('data-result="', html)
        self.assertIn('data-item-index="', html)
        self.assertIn('data-theme-toggle', html)
        self.assertNotIn('class="t-label"', html)
        self.assertIn('data-act="more"', html)
        self.assertIn("More POS actions", html)
        self.assertIn("pos-more-grid", html)
        self.assertIn("Enable unrestricted selling", html)

    def test_mobile_pos_toolbar_and_quick_products_fit_narrow_viewports(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn("viewport-fit=cover", html)
        self.assertIn('grid-template-areas:"menu ai tabs" "search search search"', html)
        self.assertIn("min-height:100dvh", html)
        wide_grid = html.index("#quick-products{grid-template-columns:repeat(auto-fill,minmax(156px,1fr));gap:12px;padding:2px}")
        mobile_grid = html.rindex("#quick-products{grid-template-columns:repeat(2,minmax(0,1fr))}")
        self.assertGreater(mobile_grid, wide_grid)

    def test_quick_sell_tab_has_live_search_products_and_shared_sale_controls(self):
        html = self.c.get("/pos/sell/").content.decode()
        for marker in ('id="quick-tab"', 'id="quick-search"', 'id="quick-products"',
                       'id="quick-cart-host"', 'id="quick-more"', 'id="quick-resize"',
                       'role="separator"', 'data-act="payment"'):
            self.assertIn(marker, html)
        self.assertIn("function queryQuick(reset, done)", html)
        self.assertIn('addEventListener("pointerdown"', html)
        self.assertIn('addEventListener("keydown"', html)
        self.assertIn("function setQuickSizeFromPointer(y)", html)
        self.assertIn("var(--quick-cart-size,40%)", html)
        self.assertIn("var(--quick-products-height,46vh)", html)
        self.assertIn('"pos-quick-product-share"', html)
        self.assertIn('"pos-quick-products-vh"', html)
        self.assertIn('"/api/catalog/search/?q="', html)
        self.assertIn('class="su-options"', html)
        self.assertIn('data-su-unit=', html)
        self.assertIn("/static/core/unit-glass.svg", html)
        self.assertIn('role="tabpanel" aria-labelledby="quick-tab"', html)
        self.assertIn('if (e.key === "Tab" && !e.shiftKey && !topDialog())', html)

    def test_more_actions_bind_click_handlers_to_the_dialog_dom(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('d.root.querySelectorAll("[data-more-action]")', html)
        self.assertNotIn('d.querySelectorAll("[data-more-action]")', html)

    def test_tablet_pos_shows_touch_actions_and_browses_products_without_typing(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn("@media (max-width:1200px)", html)
        self.assertIn("body.pos{height:auto;min-height:100vh;overflow:auto}", html)
        self.assertIn(".bar{order:-2;justify-content:flex-start;position:static}", html)
        self.assertIn('var browseMode = window.matchMedia', html)
        self.assertIn('if (browseMode) query(true);', html)
        self.assertIn('&browse=1', html)

    def test_report_pages_use_shared_responsive_date_filters(self):
        manager = self.other_client(self.manager)
        for path in ("/manage/sales-report/", "/manage/reports/", "/manage/charts/"):
            with self.subTest(path=path):
                response = manager.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'class="filter-form filter-form--dates')

    def test_payment_methods_are_tappable_and_keep_desktop_number_shortcuts(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('data-payment-index=', html)
        self.assertIn("Tap to choose", html)
        self.assertIn("Press ", html)

    def test_help_includes_lock_and_theme_shortcuts(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn("Ctrl+Alt+L", html)
        self.assertIn("Alt+T", html)

    def test_manager_can_change_a_shortcut_and_a_clash_falls_back_to_defaults(self):
        ShopSettings.objects.filter(pk=1).update(pos_shortcuts={"hold": "Alt+H"})
        self.assertEqual(self.c.get("/api/sales/config/").json()["shortcuts"]["hold"], "Alt+H")
        ShopSettings.objects.filter(pk=1).update(pos_shortcuts={"hold": "F9"})       # clashes with Complete
        self.assertEqual(self.c.get("/api/sales/config/").json()["shortcuts"]["hold"], "F5")

    def test_settings_validation_rejects_clashes_and_reserved_keys(self):
        from django.core.exceptions import ValidationError
        shop = ShopSettings.load()
        for bad in ({"hold": "F9"}, {"hold": "Ctrl+W"}, {"hold": "A"}, {"nonsense": "F2"}, {"hold": "Escape"}):
            shop.pos_shortcuts = bad
            with self.assertRaises(ValidationError, msg=bad):
                shop.full_clean()
        shop.pos_shortcuts = {"hold": "alt+h"}
        shop.full_clean()

    def test_pos_login_hands_a_ready_cashier_to_the_sales_screen(self):
        self.assertIn("/pos/sell/", self.c.get("/app/pos/").content.decode())
        self.assertEqual(self.c.get("/api/sales/config/").json()["cashier"], self.cashier.display_name)

    def test_scanner_and_lock_controls_are_available_on_the_active_pos_page(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('id="scan" autocomplete="off"', html)
        self.assertNotIn('id="scan" autofocus', html)
        self.assertIn('id="lock-pos"', html)
        self.assertIn("Ctrl+Alt+L", html)
        self.assertIn('/api/pos/lock/', html)
        self.assertIn('e.key === "Enter"', html)

    def test_mobile_pos_does_not_automatically_focus_the_scan_field(self):
        html = self.c.get("/pos/sell/").content.decode()
        self.assertIn('function isCoarsePointer() { return !!(window.matchMedia && window.matchMedia("(pointer: coarse)").matches); }', html)
        self.assertIn('if (!S.stack.length && !isCoarsePointer())', html)

    def test_every_element_and_endpoint_the_script_uses_exists(self):
        html = self.c.get("/pos/sell/").content.decode()
        paths = set(re.findall(r'"(/api/[^"]+)"(?!\s*\+)', html))
        self.assertTrue(paths)
        for path in paths:
            resolve(path)                            # raises Resolver404 if the screen calls an endpoint that does not exist
        self.assertIn("print_job_id", html)


class ApprovalHandshakeTests(ScreenCase):
    """What the screen does when a supervisor must approve: ask, get a token, send the same request again."""

    def test_refusal_tells_the_screen_what_to_ask_for_and_the_retry_works(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111", "quantity": 2})
        cart = self.c.get("/api/sales/cart/").json()["cart"]
        item = cart["items"][0]
        res = post(self.c, "/api/sales/cart/remove/", {"item_id": item["id"], "reason": "Removed at the till"})
        body = res.json()
        self.assertFalse(body["ok"])
        need = body["approval_required"]
        self.assertEqual((need["action"], need["object_ref"]), ("remove_item", item["ref"]))
        self.assertEqual(need["label"], "Remove scanned item from sale")
        self.assertEqual(len(self.c.get("/api/sales/cart/").json()["cart"]["items"]), 1)    # nothing was removed

        ask = post(self.c, "/api/approvals/request/", {"action": need["action"], "approver_username": "sup",
                                                       "secret": "4321", "reason": "Wrong item", "object_ref": need["object_ref"]})
        self.assertTrue(ask.json()["ok"])
        res = post(self.c, "/api/sales/cart/remove/", {"item_id": item["id"], "approval_token": ask.json()["token"],
                                                       "reason": "Wrong item"})
        self.assertTrue(res.json()["ok"])
        self.assertEqual(res.json()["cart"]["items"], [])

    def test_unrestricted_selling_requires_approval_and_is_shift_scoped(self):
        state = self.c.get("/api/sales/config/").json()
        self.assertFalse(state["unrestricted_selling"])
        enable = post(self.c, "/api/sales/shift/unrestricted/", {"enabled": True})
        requirement = enable.json()["approval_required"]
        self.assertEqual(requirement["action"], "unrestricted_selling")

        approval = post(self.c, "/api/approvals/request/", {
            "action": requirement["action"], "object_ref": requirement["object_ref"],
            "approver_username": "sup", "secret": "4321", "reason": "Busy service",
        }).json()
        self.assertTrue(approval["ok"])
        enabled = post(self.c, "/api/sales/shift/unrestricted/",
                       {"enabled": True, "approval_token": approval["token"]})
        self.assertTrue(enabled.json()["ok"])
        self.assertTrue(self.c.get("/api/sales/config/").json()["unrestricted_selling"])

        self.assertTrue(post(self.c, "/api/sales/shift/unrestricted/", {"enabled": False}).json()["ok"])
        self.assertFalse(self.c.get("/api/sales/config/").json()["unrestricted_selling"])

    def test_wrong_pin_or_token_is_a_plain_error_not_another_approval_request(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        item = self.c.get("/api/sales/cart/").json()["cart"]["items"][0]
        res = post(self.c, "/api/sales/cart/remove/", {"item_id": item["id"], "approval_token": "forged", "reason": "x"})
        self.assertFalse(res.json()["ok"])
        self.assertNotIn("approval_required", res.json())

    def test_discount_price_and_void_ask_for_the_right_approval(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        cart = self.c.get("/api/sales/cart/").json()["cart"]
        item = cart["items"][0]
        got = post(self.c, "/api/sales/cart/discount/", {"item_id": item["id"], "percent": "10"}).json()
        self.assertEqual(got["approval_required"]["action"], "exceptional_discount")
        got = post(self.c, "/api/sales/cart/price/", {"item_id": item["id"], "price": "3000"}).json()
        self.assertEqual(got["approval_required"]["action"], "price_change")
        got = post(self.c, "/api/sales/cart/void/", {"reason": "Customer left"}).json()
        self.assertEqual((got["approval_required"]["action"], got["approval_required"]["object_ref"]),
                         ("void_sale", cart["ref"]))


class ReceiptAsTheScreenUsesItTests(ScreenCase):
    def sell(self, tendered="8000"):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111", "quantity": 2})
        return post(self.c, "/api/sales/checkout/cash/", {"tendered": tendered}).json()

    def test_receipt_printing_keeps_local_dialog_when_server_printer_is_not_configured(self):
        done = self.sell()
        with patch.dict("os.environ", {"WINESPOS_RECEIPT_PRINTER": ""}):
            response = self.c.get(f"/api/sales/receipt/{done['sale_id']}/").json()
        self.assertTrue(response["ok"])
        self.assertFalse(response["desktop_print"])
        self.assertNotIn("print_job_id", response)
        self.assertFalse(ReceiptPrintJob.objects.exists())

    def test_assigned_desktop_tills_use_the_shared_agent_and_unassigned_tills_print_locally(self):
        direct_sale = self.sell()
        direct_response = self.c.get(
            f"/api/sales/receipt/{direct_sale['sale_id']}/",
            HTTP_X_WINESPOS_CLIENT="desktop",
        ).json()
        self.assertTrue(direct_response["desktop_print"])
        self.assertNotIn("print_job_id", direct_response)
        self.assertFalse(ReceiptPrintJob.objects.filter(sale_id=direct_sale["sale_id"]).exists())

        device = ReceiptAgentDevice.objects.create(
            name="Shared printer host",
            token_hash="a" * 64,
            printer_name="Receipt printer",
        )
        device.tills.add(self.till1, self.till2)
        assigned_sale = self.sell()
        assigned_response = self.c.get(
            f"/api/sales/receipt/{assigned_sale['sale_id']}/",
            HTTP_X_WINESPOS_CLIENT="desktop",
        ).json()
        self.assertFalse(assigned_response["desktop_print"])
        assigned_job = ReceiptPrintJob.objects.get(pk=assigned_response["print_job_id"])
        self.assertEqual(assigned_job.target, ReceiptPrintJob.LOCAL_AGENT)

        printer_response = self.c.get(
            "/api/receipt/printer/",
            HTTP_X_WINESPOS_CLIENT="desktop",
        ).json()
        self.assertEqual(printer_response["printer_name"], "Receipt printer")
        self.assertTrue(printer_response["shared_agent"])
        till2_printer_response = self.other_client(self.cashier, till=2).get(
            "/api/receipt/printer/",
            HTTP_X_WINESPOS_CLIENT="desktop",
        ).json()
        self.assertEqual(till2_printer_response["printer_name"], "Receipt printer")
        self.assertTrue(till2_printer_response["shared_agent"])

        website_sale = self.sell()
        website_response = self.c.get(f"/api/sales/receipt/{website_sale['sale_id']}/").json()
        job = ReceiptPrintJob.objects.get(pk=website_response["print_job_id"])
        self.assertEqual(job.target, ReceiptPrintJob.LOCAL_AGENT)

    def test_receipt_job_worker_states_are_persisted(self):
        done = self.sell()
        job = ReceiptPrintJob.objects.create(
            sale_id=done["sale_id"], requested_by=self.cashier, kind=ReceiptPrintJob.ORIGINAL, payload={"lines": []})
        self.assertEqual(printing.claim_receipt_print_job(), job.pk)
        job.refresh_from_db()
        self.assertEqual((job.status, job.attempts), (ReceiptPrintJob.PRINTING, 1))
        printing.finish_receipt_print_job(job.pk, error="Printer is offline.")
        job.refresh_from_db()
        self.assertEqual((job.status, job.error), (ReceiptPrintJob.FAILED, "Printer is offline."))

    def test_printer_worker_dispatches_drawer_jobs_as_raw_commands(self):
        with patch("desktop.printers.open_cash_drawer") as open_drawer, \
                patch("sales.printing.print_receipt_payload") as print_receipt:
            printing.print_job(ReceiptPrintJob.DRAWER, {}, "Till printer")
        open_drawer.assert_called_once_with("Till printer")
        print_receipt.assert_not_called()

        with patch("sales.printing.print_receipt_payload") as print_receipt:
            printing.print_job(ReceiptPrintJob.ORIGINAL, {"lines": ["Receipt"]}, "Till printer")
        print_receipt.assert_called_once_with({"lines": ["Receipt"]}, "Till printer")

    def test_cash_drawer_open_is_permission_gated_and_requires_a_printer(self):
        self.assertFalse(self.c.get("/api/sales/config/").json()["can"]["cash_drawer"])
        denied = post(self.c, "/api/sales/drawer/open/")
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(ReceiptPrintJob.objects.exists())

        CashierShift.objects.create(
            till=self.till2,
            cashier=self.manager,
            authorized_by=self.manager,
            opening_float=D("0"),
        )
        manager_client = self.other_client(self.manager, till=2)
        self.assertTrue(manager_client.get("/api/sales/config/").json()["can"]["cash_drawer"])
        with patch("sales.printing.receipt_agent_enabled", return_value=False), \
                patch("sales.printing.configured_printer", return_value=""):
            unavailable = post(manager_client, "/api/sales/drawer/open/")
        self.assertEqual(unavailable.status_code, 400)
        self.assertFalse(ReceiptPrintJob.objects.exists())

    def test_manager_cash_drawer_open_queues_and_audits_a_till_printer_job(self):
        CashierShift.objects.create(
            till=self.till2,
            cashier=self.manager,
            authorized_by=self.manager,
            opening_float=D("0"),
        )
        manager_client = self.other_client(self.manager, till=2)
        with patch("sales.printing.receipt_agent_enabled", return_value=False), \
                patch("sales.printing.configured_printer", return_value="Till receipt printer"):
            response = post(manager_client, "/api/sales/drawer/open/").json()

        self.assertTrue(response["ok"])
        job = ReceiptPrintJob.objects.get(pk=response["print_job_id"])
        self.assertEqual(
            (job.kind, job.status, job.target, job.sale_id, job.till_id),
            (ReceiptPrintJob.DRAWER, ReceiptPrintJob.QUEUED, ReceiptPrintJob.SERVER, None, self.till2.pk),
        )
        audit_entry = AuditLog.objects.get(action="cash_drawer.open_requested")
        self.assertEqual((audit_entry.actor, audit_entry.till_number), (self.manager, self.till2.number))
        self.assertEqual(
            manager_client.get(f"/api/sales/receipt/jobs/{job.pk}/").json()["status"],
            ReceiptPrintJob.QUEUED,
        )

    def test_cash_drawer_queues_to_the_till_agent_without_a_server_printer(self):
        CashierShift.objects.create(
            till=self.till2,
            cashier=self.manager,
            authorized_by=self.manager,
            opening_float=D("0"),
        )
        manager_client = self.other_client(self.manager, till=2)
        with patch("sales.printing.receipt_agent_enabled", return_value=True), \
                patch("sales.printing.configured_printer", return_value=""):
            response = post(manager_client, "/api/sales/drawer/open/").json()

        self.assertTrue(response["ok"])
        job = ReceiptPrintJob.objects.get(pk=response["print_job_id"])
        self.assertEqual((job.kind, job.target, job.till_id),
                         (ReceiptPrintJob.DRAWER, ReceiptPrintJob.LOCAL_AGENT, self.till2.pk))

    def test_cash_checkout_automatically_queues_xprinter_drawer_kick_after_sale(self):
        with patch("sales.printing.receipt_agent_enabled", return_value=False), \
                patch("sales.printing.configured_printer", return_value="XP-Q80B"):
            done = self.sell()
        self.assertTrue(done["ok"])
        job = ReceiptPrintJob.objects.get(sale_id=done["sale_id"], kind=ReceiptPrintJob.DRAWER)
        self.assertEqual((job.status, job.target, job.till_id),
                         (ReceiptPrintJob.QUEUED, ReceiptPrintJob.SERVER, None))
        self.assertEqual(done["drawer_job_id"], job.pk)
        self.assertTrue(AuditLog.objects.filter(action="cash_drawer.auto_kick_queued", object_ref=str(done["sale_id"])).exists())

    def test_cashless_mpesa_sale_does_not_kick_open_cash_drawer(self):
        from sales.models import MpesaTransaction
        from django.test import override_settings
        from .test_phase4a import CFG
        with override_settings(MPESA=CFG):
            post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
            txn = MpesaTransaction.objects.create(trans_id="NODRAWER001", source="C2B", amount=D("3500.00"))
            response = post(self.c, "/api/sales/checkout/", {"mpesa_ids": [txn.pk]}).json()
        self.assertTrue(response["ok"])
        self.assertFalse(ReceiptPrintJob.objects.filter(sale_id=response["sale_id"], kind=ReceiptPrintJob.DRAWER).exists())
        self.assertIsNone(response["drawer_job_id"])

    def test_checkout_answer_has_what_the_done_box_shows(self):
        done = self.sell()
        self.assertTrue(done["ok"])
        self.assertEqual((done["total"], done["change"]), ("7000.00", "1000.00"))
        self.assertTrue(done["number"].startswith("T1-"))
        self.assertIsNone(done["cart"]["id"])

    def test_original_prints_once_then_only_a_supervisor_can_reprint_and_it_is_marked(self):
        done = self.sell()
        with patch.dict("os.environ", {"WINESPOS_RECEIPT_PRINTER": "test-printer"}):
            first = self.c.get(f"/api/sales/receipt/{done['sale_id']}/").json()
        self.assertTrue(first["ok"])
        job = ReceiptPrintJob.objects.get(pk=first["print_job_id"])
        self.assertEqual((job.kind, job.status, job.payload["paper_mm"]),
                         (ReceiptPrintJob.ORIGINAL, ReceiptPrintJob.QUEUED, first["paper_mm"]))
        status = self.c.get(f"/api/sales/receipt/jobs/{job.pk}/").json()
        self.assertEqual(status["status"], ReceiptPrintJob.QUEUED)
        text = "\n".join(first["lines"])
        for expected in (done["number"], self.cashier.display_name, "Authorized by: " + self.supervisor.display_name,
                         "7,000.00", "Change", "1,000.00"):
            self.assertIn(expected, text)
        self.assertNotIn("DUPLICATE", text)
        self.assertNotIn("2,400", text)                                   # buying cost is never printed
        again = self.c.get(f"/api/sales/receipt/{done['sale_id']}/").json()
        self.assertFalse(again["ok"])
        self.assertIn("already printed", again["error"])
        self.assertEqual(post(self.c, f"/api/sales/receipt/{done['sale_id']}/reprint/").status_code, 403)
        CashierShift.objects.create(till=self.till2, cashier=self.supervisor, authorized_by=self.manager)
        sup = self.other_client(self.supervisor, till=2)
        with patch.dict("os.environ", {"WINESPOS_RECEIPT_PRINTER": "test-printer"}):
            dup = post(sup, f"/api/sales/receipt/{done['sale_id']}/reprint/").json()
        self.assertTrue(dup["ok"])
        self.assertEqual(ReceiptPrintJob.objects.get(pk=dup["print_job_id"]).kind, ReceiptPrintJob.DUPLICATE)
        self.assertIn("*** DUPLICATE RECEIPT ***", "\n".join(dup["lines"]))
        self.assertEqual(Sale.objects.get(pk=done["sale_id"]).reprint_count, 1)

    def test_paper_width_changes_the_line_length_the_printer_gets(self):
        from core.models import ReceiptSettings
        ReceiptSettings.objects.filter(pk=1).update(paper_width_mm=58)
        done = self.sell()
        res = self.c.get(f"/api/sales/receipt/{done['sale_id']}/").json()
        self.assertEqual(res["paper_mm"], 58)
        self.assertTrue(all(len(line) <= 32 for line in res["lines"]))

    def test_held_sale_round_trip_through_the_endpoints_the_screen_calls(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111", "quantity": 2})
        post(self.c, "/api/sales/cart/customer/", {"name": "Mr Otieno"})
        self.assertTrue(post(self.c, "/api/sales/cart/hold/", {"label": "Otieno"}).json()["ok"])
        self.assertIsNone(self.c.get("/api/sales/cart/").json()["cart"]["id"])
        held = self.c.get("/api/sales/held/").json()["held"]
        self.assertEqual((held[0]["label"], held[0]["items"], held[0]["total"]), ("Otieno", 2, "7000.00"))
        back = post(self.c, "/api/sales/held/resume/", {"sale_id": held[0]["id"]}).json()
        self.assertEqual((back["cart"]["count"], back["cart"]["customer"]), (2, "Mr Otieno"))

    def test_small_screen_pos_has_touch_buttons_for_held_sales_and_mpesa_actions(self):
        from django.template.loader import render_to_string
        page = render_to_string("sales/pos.html", {"shop_name": "Test Shop", "till_number": 1})
        self.assertIn('data-act="retrieve"', page)
        self.assertIn("Search M-PESA code", page)
        self.assertIn("Send STK push", page)
        self.assertIn("#local-fallback-link[hidden],#pwa-install[hidden]{display:none!important}", page)

    def test_shift_summary_fields_the_screen_shows(self):
        self.sell()
        s = self.c.get("/api/sales/shift/summary/").json()["shift"]
        self.assertEqual((s["sales_count"], s["sales_total"], s["cash_sales"], s["opening_float"], s["cash_in_drawer_expected"]),
                         (1, "7000.00", "7000.00", "5000.00", "12000.00"))


class ManagerScreenTests(ScreenCase):
    def make_sale(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        return post(self.c, "/api/sales/cart/customer/", {"name": "Zawadi"}) and post(
            self.c, "/api/sales/checkout/cash/", {"tendered": "3500"}).json()

    def test_pages_are_permission_gated(self):
        done = self.make_sale()
        urls = ["/manage/sales/", "/manage/tills/", f"/manage/sales/{done['sale_id']}/"]
        for url in urls:
            self.assertEqual(self.c.get(url).status_code, 403, url)          # a cashier may not browse every sale
            mgr = self.other_client(self.manager)
            self.assertEqual(mgr.get(url).status_code, 200, url)

    def test_sales_search_detail_and_tills_content(self):
        done = self.make_sale()
        mgr = self.other_client(self.manager)
        self.assertIn(done["number"], mgr.get("/manage/sales/?q=Zawadi").content.decode())
        self.assertNotIn(done["number"], mgr.get("/manage/sales/?q=Nobody").content.decode())
        detail = mgr.get(f"/manage/sales/{done['sale_id']}/").content.decode()
        for text in (done["number"], "Johnnie Walker Black 750ml", "3500.00", "Reprint receipt"):
            self.assertIn(text, detail)
        tills = mgr.get("/manage/tills/").content.decode()
        self.assertIn(self.cashier.display_name, tills)
        self.assertIn(self.supervisor.display_name, tills)

    def test_open_carts_are_not_listed_as_sales(self):
        post(self.c, "/api/sales/cart/add/", {"code": "6001111111111"})
        mgr = self.other_client(self.manager)
        self.assertNotIn("In progress", mgr.get("/manage/sales/").content.decode())
        pk = Sale.objects.get().pk
        self.assertEqual(mgr.get(f"/manage/sales/{pk}/").status_code, 404)
