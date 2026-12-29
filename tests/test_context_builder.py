import json
import unittest
from datetime import date

from context_builder import DATA, ContextBuilder, find_order_ids, last_day


class DataTest(unittest.TestCase):
    """Проверяет целостность данных, а не качество поиска."""

    def setUp(self):
        self.builder = ContextBuilder()
        lines = (DATA / "requests.jsonl").read_text(encoding="utf-8").splitlines()
        self.requests = [json.loads(line) for line in lines]

    def test_all_rules_are_parsed(self):
        text = (DATA / "reglament.md").read_text(encoding="utf-8")
        self.assertEqual(len(self.builder.rules), text.count("\n### "))

    def test_periods_match_reglament(self):
        periods = self.builder.periods
        for period in [periods["defect"], *periods["categories"].values()]:
            text = " ".join(self.builder.by_id[i]["text"] for i in period["rules"])
            if period["days"] is None:
                self.assertIn("возврату", text)
            else:
                self.assertIn(f"{period['days']} календарных", text)

    def test_every_order_category_has_period(self):
        for order in self.builder.orders.values():
            for item in order["items"]:
                self.assertIn(item["category"], self.builder.periods["categories"])

    def test_expected_values_exist(self):
        self.assertEqual(len({r["id"] for r in self.requests}), len(self.requests))
        for req in self.requests:
            want = req["expected"]
            for rule in want["rules"]:
                self.assertIn(rule, self.builder.by_id, req["id"])
            if want["item"]:
                names = [i["name"] for i in self.builder.orders[want["order_id"]]["items"]]
                self.assertIn(want["item"], names, req["id"])


class LogicTest(unittest.TestCase):
    """Тексты здесь свои, не из тестового набора для замера."""

    def setUp(self):
        self.build = ContextBuilder().build

    def test_order_number(self):
        self.assertEqual(find_order_ids("номер заказа: 1001"), ["1001"])
        self.assertEqual(find_order_ids("заказ на 1500 рублей"), [])
        self.assertEqual(find_order_ids("заказы 1001, 1002 и 1003"), ["1001", "1002", "1003"])
        self.assertEqual(find_order_ids("купила в 2026 году"), [])

    def test_last_day(self):
        self.assertEqual(last_day("2026-12-31", 7), date(2027, 1, 7))
        self.assertIsNone(last_day(None, 7))

    def test_deadline_is_inclusive(self):
        text = "Возврат по заказу 1002"
        self.assertTrue(self.build(text, "2026-12-27")["return_in_time"])
        self.assertFalse(self.build(text, "2026-12-28")["return_in_time"])

    def test_statuses(self):
        cases = {
            "Возврат по заказу 1001": "ok",
            "Возврат по заказу 1005": "item_not_specified",
            "Возврат по заказу 7777": "order_not_found",
            "Возврат по заказу 1014": "not_delivered",
            "Заказы 1001 и 1002, возврат": "several_orders",
            "Нужен возврат": "order_not_specified",
        }
        for text, status in cases.items():
            self.assertEqual(self.build(text, "2026-12-24")["status"], status, text)

    def test_rules_are_limited_and_unique(self):
        ids = [r["id"] for r in self.build("Возврат крема, заказ 1007", "2026-12-24")["rules"]]
        self.assertLessEqual(len(ids), 5)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[:2], ["1.1", "3.2"])


if __name__ == "__main__":
    unittest.main()
