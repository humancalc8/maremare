"""Scanner parsing tests for GTIN, batch and expiry values encoded in GS1 QR/DataMatrix labels."""
import unittest

from catalog import codes


class GS1ScannerParsingTests(unittest.TestCase):
    def test_parenthesized_gs1_elements(self):
        parsed = codes.parse_gs1("(01)09506000134352(17)271231(10)LOT9(21)SER1")
        self.assertEqual(parsed["gtin"], "09506000134352")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")
        self.assertEqual(parsed["batch"], "LOT9")
        self.assertEqual(parsed["serial"], "SER1")
        self.assertEqual(codes.from_scanner("(01)09506000134352(17)271231"), "09506000134352")

    def test_raw_gs1_element_string(self):
        parsed = codes.parse_gs1("010950600013435217271231")
        self.assertEqual(parsed["gtin"], "09506000134352")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")

    def test_gs1_day_zero_means_month_end(self):
        parsed = codes.parse_gs1("(01)09506000134352(17)271200")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")

    def test_group_separator_keeps_batch_and_serial_boundaries(self):
        parsed = codes.parse_gs1("01095060001343521727123110LOT9\x1d21SER1")
        self.assertEqual(parsed["gtin"], "09506000134352")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")
        self.assertEqual(parsed["batch"], "LOT9")
        self.assertEqual(parsed["serial"], "SER1")

    def test_digital_link_url(self):
        parsed = codes.parse_gs1("https://id.gs1.org/01/09506000134352/17/271231")
        self.assertEqual(parsed["gtin"], "09506000134352")
        self.assertEqual(parsed["expiry_date"], "2027-12-31")

    def test_invalid_gtin_is_not_treated_as_a_product_id(self):
        parsed = codes.parse_gs1("(01)09506000134353(17)271231")
        self.assertNotIn("gtin", parsed)
        self.assertEqual(codes.from_scanner("(01)09506000134353(17)271231"), "(01)09506000134353(17)271231")

    def test_plain_serial_and_shop_sku_are_left_as_local_codes(self):
        self.assertEqual(codes.from_scanner("SERIAL-ABC-2027"), "SERIAL-ABC-2027")


if __name__ == "__main__":
    unittest.main()
