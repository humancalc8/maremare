from django.test import SimpleTestCase

from .services import is_shop_name_question, is_stock_question, is_obviously_managerial_question


class NaturalQuestionRoutingTests(SimpleTestCase):
    def test_shop_name_questions_accept_conversational_wording(self):
        for question in (
            "What's the shop's name?",
            "what is the name of our shop",
            "what is this store called",
            "whats the shops name",
        ):
            with self.subTest(question=question):
                self.assertTrue(is_shop_name_question(question))

    def test_stock_questions_route_to_product_cards(self):
        for question in (
            "Which products are in stock?",
            "show me what we have",
            "list available items",
            "what products do we have in the shop",
            "show products in stok",
        ):
            with self.subTest(question=question):
                self.assertTrue(is_stock_question(question))

    def test_cashier_stock_questions_are_restricted_even_with_a_typo(self):
        self.assertTrue(is_obviously_managerial_question("show products in stok"))
        self.assertTrue(is_obviously_managerial_question("how much did we sell yesterday"))

    def test_product_sales_are_not_confused_with_in_stock_list(self):
        self.assertFalse(is_stock_question("which products sold most last week"))
